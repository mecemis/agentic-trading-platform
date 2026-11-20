"""US-equity news from the Alpaca news API.

Why this source and not a second Finviz index: Finviz's stock news pages parse
fine but carry **no ticker badges at all** (checked — the crypto index has them,
the stock index does not), so ingesting them would add headlines that can never
be attached to a symbol. That is the state equity news was already in: general
market feeds arriving and nothing tagging them to AAPL.

Alpaca's endpoint is symbol-tagged at the source (``symbols: ["AAPL","KLAR"]``
on every item), batched by symbol list, and free with the keys this platform
already holds for bars. Tags flow into the mapper's explicit-tag path, which is
the only route by which an equity ticker is allowed to match — ordinary-word
tickers (V, MA, HD, KO, ALL, KEY) must never be matched from prose.

Not robots-gated: this is an authenticated JSON API being used as intended, not
a page being scraped.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from llm_research_svc.news.models import NewsItemDraft, PublishedAtPrecision
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

#: Symbols per request. Alpaca accepts long lists; this keeps a single URL sane
#: and bounds the blast radius of one bad batch.
_BATCH_SIZE = 50
#: Hard ceiling on pagination per cycle, so a wide backlog cannot stall ingest.
_MAX_PAGES_PER_BATCH = 5


def _parse_dt(raw: str | None, *, fallback: datetime) -> datetime:
    if not raw:
        return fallback
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return fallback


def parse_alpaca_news(payload: dict[str, Any], *, now: datetime) -> list[NewsItemDraft]:
    """Alpaca news payload → drafts. Pure, so the shape is testable offline."""
    drafts: list[NewsItemDraft] = []
    for item in payload.get("news") or []:
        url = str(item.get("url") or "").strip()
        headline = str(item.get("headline") or "").strip()
        if not url or not headline:
            # Some wire items carry no public URL; without one there is no
            # dedup key and no article to open, so it is not storable.
            continue
        symbols = [str(s).strip().upper() for s in (item.get("symbols") or []) if str(s).strip()]
        drafts.append(
            NewsItemDraft(
                title=headline,
                canonical_url=url,
                publisher=str(item.get("source") or "alpaca").strip() or "alpaca",
                published_at=_parse_dt(item.get("created_at"), fallback=now),
                published_at_precision=PublishedAtPrecision.MINUTE,
                source="alpaca_news",
                source_url=url,
                raw_tags=symbols,
                summary=str(item.get("summary") or "").strip(),
            )
        )
    return drafts


class AlpacaNewsSource:
    """Fetches recent news for the platform's live equity universe."""

    name = "alpaca_news"

    def __init__(
        self,
        *,
        api_key_id: str,
        api_secret_key: str,
        symbols_source: Callable[[], Awaitable[list[str]]],
        base_url: str = "https://data.alpaca.markets",
        lookback_minutes: float = 240.0,
        limit_per_page: int = 50,
        timeout_s: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key_id = api_key_id
        self._api_secret_key = api_secret_key
        self._symbols_source = symbols_source
        self._base_url = base_url.rstrip("/")
        self._lookback = timedelta(minutes=lookback_minutes)
        self._limit = limit_per_page
        self._timeout_s = timeout_s
        self._transport = transport

    async def fetch_index(self) -> list[NewsItemDraft]:
        symbols = await self._symbols_source()
        if not symbols:
            logger.info("alpaca_news_skipped", reason="empty_universe")
            return []

        now = get_clock().now()
        start = (now - self._lookback).astimezone(UTC).isoformat().replace("+00:00", "Z")
        drafts: list[NewsItemDraft] = []
        seen: set[str] = set()

        headers = {
            "APCA-API-KEY-ID": self._api_key_id,
            "APCA-API-SECRET-KEY": self._api_secret_key,
        }
        async with httpx.AsyncClient(
            base_url=self._base_url, headers=headers, timeout=self._timeout_s, transport=self._transport
        ) as client:
            for i in range(0, len(symbols), _BATCH_SIZE):
                batch = symbols[i : i + _BATCH_SIZE]
                page_token: str | None = None
                for _ in range(_MAX_PAGES_PER_BATCH):
                    params: dict[str, Any] = {
                        "symbols": ",".join(batch),
                        "start": start,
                        "limit": self._limit,
                        "sort": "desc",
                    }
                    if page_token:
                        params["page_token"] = page_token
                    resp = await client.get("/v1beta1/news", params=params)
                    resp.raise_for_status()
                    payload = resp.json()
                    for draft in parse_alpaca_news(payload, now=now):
                        # One article commonly tags several symbols and so comes
                        # back in several batches; the store dedups too, but not
                        # re-fetching its body is worth the set.
                        if draft.canonical_url in seen:
                            continue
                        seen.add(draft.canonical_url)
                        drafts.append(draft)
                    page_token = payload.get("next_page_token")
                    if not page_token:
                        break

        logger.info("alpaca_news_fetched", symbols=len(symbols), articles=len(drafts))
        return drafts
