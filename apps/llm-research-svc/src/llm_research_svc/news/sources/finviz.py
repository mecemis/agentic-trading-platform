"""Finviz crypto news index source (https://finviz.com/news?v=5).

Finviz is used as a news *index*: each table row carries a relative/day
timestamp, the publisher-hosted article URL + title, the publisher name and
crypto ticker badges (e.g. ``/crypto_charts?t=BTCUSD`` → ``BTC``). Article
bodies are fetched separately from the original publisher (robots-gated).

Parsing uses the stdlib :class:`html.parser.HTMLParser` (no new dependency);
the page is server-rendered, so no JS execution is needed. The fetcher is
injected, so the transform is fully testable from a saved HTML fixture.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit
from zoneinfo import ZoneInfo

from llm_research_svc.news.http import HttpFetcher
from llm_research_svc.news.models import NewsItemDraft, PublishedAtPrecision
from llm_research_svc.news.robots import RobotsGate
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

_BASE_URL = "https://finviz.com"
# Finviz renders clock times in US/Eastern.
_FINVIZ_TZ = ZoneInfo("America/New_York")

_RE_MINUTES = re.compile(r"^(\d+)\s*min", re.IGNORECASE)
_RE_HOURS = re.compile(r"^(\d+)\s*hour", re.IGNORECASE)
_RE_MONTH_DAY = re.compile(r"^([A-Z][a-z]{2})-(\d{1,2})$")
_RE_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})(AM|PM)$", re.IGNORECASE)

_MONTHS = {
    m: i
    for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), start=1)
}


def parse_finviz_timestamp(label: str, *, now: datetime) -> tuple[datetime, PublishedAtPrecision]:
    """Convert a Finviz age/date label ('38 min', '2 hours', 'Jul-05') to UTC."""
    text = label.strip()
    if m := _RE_MINUTES.match(text):
        return now - timedelta(minutes=int(m.group(1))), PublishedAtPrecision.MINUTE
    if m := _RE_HOURS.match(text):
        return now - timedelta(hours=int(m.group(1))), PublishedAtPrecision.MINUTE
    if m := _RE_MONTH_DAY.match(text):
        month = _MONTHS.get(m.group(1))
        if month is not None:
            candidate = now.replace(month=month, day=int(m.group(2)), hour=0, minute=0, second=0, microsecond=0)
            if candidate > now + timedelta(days=1):  # e.g. 'Dec-31' read in January
                candidate = candidate.replace(year=candidate.year - 1)
            return candidate, PublishedAtPrecision.DAY
    if m := _RE_CLOCK.match(text):
        hour, minute, meridiem = int(m.group(1)), int(m.group(2)), m.group(3).upper()
        hour = hour % 12 + (12 if meridiem == "PM" else 0)
        local = now.astimezone(_FINVIZ_TZ).replace(hour=hour, minute=minute, second=0, microsecond=0)
        return local.astimezone(now.tzinfo), PublishedAtPrecision.MINUTE
    return now, PublishedAtPrecision.UNKNOWN


def ticker_to_asset(ticker: str) -> str:
    """'BTCUSD' / 'BTCUSDT' → 'BTC'."""
    upper = ticker.strip().upper()
    for suffix in ("USDT", "USD"):
        if upper.endswith(suffix) and len(upper) > len(suffix):
            return upper[: -len(suffix)]
    return upper


@dataclass(slots=True)
class _Row:
    date_label: str = ""
    title: str = ""
    href: str = ""
    publisher: str = ""
    tickers: list[str] = field(default_factory=list)


class _NewsTableParser(HTMLParser):
    """Extracts ``news_table-row`` rows from the Finviz news page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[_Row] = []
        self._row: _Row | None = None
        self._collecting: str | None = None  # 'date' | 'title' | 'publisher'
        self._anchor_depth = 0

    @staticmethod
    def _cls(attrs: list[tuple[str, str | None]]) -> str:
        return next((v or "" for k, v in attrs if k == "class"), "")

    @staticmethod
    def _href(attrs: list[tuple[str, str | None]]) -> str:
        return next((v or "" for k, v in attrs if k == "href"), "")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        cls = self._cls(attrs)
        if tag == "tr":
            self._row = _Row() if "news_table-row" in cls else None
            return
        if self._row is None:
            return
        if tag == "td" and "news_date-cell" in cls and not self._row.date_label:
            self._collecting = "date"
        elif tag == "a":
            href = self._href(attrs)
            if "nn-tab-link" in cls:
                self._row.href = href
                self._collecting = "title"
                self._anchor_depth = 1
            elif "/crypto_charts?" in href or "/quote.ashx?" in href:
                # Ticker badges: crypto pages link /crypto_charts?t=BTCUSD,
                # stock rows link /quote.ashx?t=AAPL (equities lane E2.4).
                query = parse_qs(urlsplit(href).query)
                for ticker in query.get("t", []):
                    self._row.tickers.append(ticker)
            elif self._collecting == "title":
                self._anchor_depth += 1
        elif tag == "span" and "news_date-cell" in cls:
            self._collecting = "publisher"

    def handle_endtag(self, tag: str) -> None:
        if self._row is None:
            return
        if tag == "tr":
            if self._row.title and self._row.href:
                self.rows.append(self._row)
            self._row = None
            self._collecting = None
        elif tag == "a" and self._collecting == "title":
            self._anchor_depth -= 1
            if self._anchor_depth <= 0:
                self._collecting = None
        elif tag == "td" and self._collecting == "date" or tag == "span" and self._collecting == "publisher":
            self._collecting = None

    def handle_data(self, data: str) -> None:
        if self._row is None or self._collecting is None:
            return
        text = data.strip()
        if not text:
            return
        if self._collecting == "date":
            self._row.date_label += text
        elif self._collecting == "title":
            self._row.title += (" " if self._row.title else "") + text
        elif self._collecting == "publisher":
            self._row.publisher += (" " if self._row.publisher else "") + text


def parse_finviz_news_html(html: str, *, index_url: str, now: datetime) -> list[NewsItemDraft]:
    """Parse the Finviz news page into drafts (pure — testable from a fixture)."""
    parser = _NewsTableParser()
    parser.feed(html)
    drafts: list[NewsItemDraft] = []
    for row in parser.rows:
        published_at, precision = parse_finviz_timestamp(row.date_label, now=now)
        drafts.append(
            NewsItemDraft(
                title=row.title,
                canonical_url=urljoin(_BASE_URL, row.href),
                publisher=row.publisher,
                published_at=published_at,
                published_at_precision=precision,
                source="finviz",
                source_url=index_url,
                raw_tags=[t.upper() for t in row.tickers],
            )
        )
    return drafts


class FinvizNewsSource:
    """Robots-gated fetch + parse of the Finviz crypto news index."""

    name = "finviz"

    def __init__(self, *, fetcher: HttpFetcher, robots: RobotsGate, url: str) -> None:
        self._fetcher = fetcher
        self._robots = robots
        self._url = url

    async def fetch_index(self) -> list[NewsItemDraft]:
        if not await self._robots.allowed(self._url):
            logger.warning("finviz_index_disallowed_by_robots", url=self._url)
            return []
        result = await self._fetcher.get(self._url)
        if result.status_code != 200:
            raise RuntimeError(f"finviz index fetch failed: HTTP {result.status_code}")
        drafts = parse_finviz_news_html(result.text, index_url=self._url, now=get_clock().now())
        if not drafts:
            # A 200 page with zero rows usually means a layout change — surface it.
            logger.warning("finviz_index_parsed_empty", url=self._url, bytes=len(result.text))
        return drafts
