"""RSS/Atom news index source.

Turns any syndication feed (publisher RSS, exchange/project/regulator
announcement feeds) into :class:`NewsItemDraft` items for the shared news
pipeline. The feed XML is fetched through the shared polite fetcher (honest
UA, throttle, robots gate) and parsed with ``feedparser`` — already a service
dependency. The RSS ``<description>`` is stored as the article's initial body
(``summary``); the extraction pass upgrades it to full text when permitted.

Unlike Finviz ticker badges, RSS ``<category>`` tags are editorial labels, not
asset tickers — they are deliberately **not** forwarded as ``raw_tags``; asset
mapping for RSS articles relies on title/summary alias matching.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit

import feedparser  # type: ignore[import-untyped]

from llm_research_svc.news.http import HttpFetcher
from llm_research_svc.news.models import NewsItemDraft, PublishedAtPrecision
from llm_research_svc.news.robots import RobotsGate
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

ParseFn = Callable[[str], Any]

_MAX_SUMMARY_CHARS = 2000


class _TextStripper(HTMLParser):
    """Collects bare text from an HTML fragment (RSS summaries carry markup)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def strip_html(fragment: str) -> str:
    """HTML fragment → whitespace-normalized plain text."""
    stripper = _TextStripper()
    stripper.feed(fragment)
    return " ".join("".join(stripper.parts).split())


def _entry_published_at(entry: dict[str, Any], fallback: datetime) -> tuple[datetime, PublishedAtPrecision]:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        try:
            y, mo, d, h, mi, s = parsed[:6]
            return datetime(y, mo, d, h, mi, s, tzinfo=UTC), PublishedAtPrecision.MINUTE
        except (TypeError, ValueError):
            pass
    return fallback, PublishedAtPrecision.UNKNOWN


def entry_to_draft(
    entry: dict[str, Any],
    *,
    feed_url: str,
    feed_title: str,
    now: datetime,
) -> NewsItemDraft | None:
    """Transform one feed entry into a draft. None if it lacks title/link."""
    title = strip_html(entry.get("title") or "")
    link = (entry.get("link") or "").strip()
    if not title or not link.startswith(("http://", "https://")):
        return None
    published_at, precision = _entry_published_at(entry, now)
    summary = strip_html(entry.get("summary") or entry.get("description") or "")[:_MAX_SUMMARY_CHARS]
    return NewsItemDraft(
        title=title,
        canonical_url=link,
        publisher=feed_title,
        published_at=published_at,
        published_at_precision=precision,
        source="rss",
        source_url=feed_url,
        raw_tags=[],  # RSS categories are editorial labels, not tickers
        summary=summary,
    )


class RssNewsSource:
    """Robots-gated fetch + parse of one RSS/Atom feed."""

    def __init__(
        self,
        *,
        fetcher: HttpFetcher,
        robots: RobotsGate,
        url: str,
        parser: ParseFn = feedparser.parse,
    ) -> None:
        self._fetcher = fetcher
        self._robots = robots
        self._url = url
        self._parser = parser
        self.name = f"rss:{urlsplit(url).netloc or url}"

    async def fetch_index(self) -> list[NewsItemDraft]:
        if not await self._robots.allowed(self._url):
            logger.warning("rss_feed_disallowed_by_robots", url=self._url)
            return []
        result = await self._fetcher.get(self._url)
        if result.status_code != 200:
            raise RuntimeError(f"rss feed fetch failed: HTTP {result.status_code} ({self._url})")
        parsed = await asyncio.to_thread(self._parser, result.text)
        feed_meta = parsed.get("feed", {}) if hasattr(parsed, "get") else getattr(parsed, "feed", {})
        # Feed titles often carry a tagline ('CoinDesk: Bitcoin, Ethereum, ...');
        # keep only the name so per-publisher grouping matches the index sources.
        feed_title = strip_html(feed_meta.get("title", "")).split(":")[0].strip() or urlsplit(self._url).netloc
        now = get_clock().now()
        drafts: list[NewsItemDraft] = []
        entries = parsed.get("entries", []) if hasattr(parsed, "get") else getattr(parsed, "entries", [])
        for entry in entries:
            draft = entry_to_draft(dict(entry), feed_url=self._url, feed_title=feed_title, now=now)
            if draft is not None:
                drafts.append(draft)
        return drafts
