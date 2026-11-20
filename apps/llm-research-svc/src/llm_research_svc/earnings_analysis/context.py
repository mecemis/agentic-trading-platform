"""Context for one earnings preview: the agenda row, the record, the headlines.

Recomputes nothing. The scheduled report and the reported quarters come from
market-data-svc over HTTP — the same payloads the agenda renders — so the
narrative and the table the operator is looking at cannot disagree about the
same number at the same instant.

Headlines are best-effort and now actually exist for US tickers: they are
symbol-tagged at the source, so a preview can cite a story the numbers do not
show. A news outage must degrade the prompt, never fail the request.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import httpx

from llm_research_svc.news.store import PostgresNewsStore
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

_TIMEOUT_S = 20.0
_NEWS_LIMIT = 15
#: How far ahead to look for the scheduled report. Wider than the agenda's
#: default view so a preview still works for a name three weeks out.
_LOOKAHEAD_DAYS = 45
#: A report that has just happened is still worth reading about — the reaction
#: is the interesting part — so the window reaches back a little too.
_LOOKBACK_DAYS = 5


class EarningsContextError(RuntimeError):
    """The measured view is unavailable or the symbol is not on the agenda."""


@dataclass(frozen=True)
class EarningsContext:
    """One company's upcoming report, its record, and what is being said."""

    symbol: str
    event: dict[str, Any]
    quarters: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    news: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    generated_at: str = ""


class EarningsContextBuilder:
    """Fetches the agenda row, the reported quarters and recent headlines."""

    def __init__(self, *, news_store: PostgresNewsStore | None, market_data_url: str) -> None:
        self._news_store = news_store
        self._market_data_url = market_data_url.rstrip("/")

    async def build(self, symbol: str) -> EarningsContext:
        ticker = symbol.strip().upper()
        now = get_clock().now()
        today = now.date()

        event = await self._find_event(ticker, today)
        if event is None:
            raise EarningsContextError(
                f"no scheduled report for {ticker!r} in the stored agenda — the source publishes "
                "about three weeks ahead, so a company reporting later is simply not listed yet"
            )

        quarters = await self._fetch_quarters(ticker)
        news = await self._fetch_news(ticker)
        return EarningsContext(
            symbol=ticker,
            event=event,
            quarters=tuple(quarters),
            news=tuple(news),
            generated_at=now.isoformat(),
        )

    async def _find_event(self, symbol: str, today: date) -> dict[str, Any] | None:
        params = {
            "from": (today - timedelta(days=_LOOKBACK_DAYS)).isoformat(),
            "to": (today + timedelta(days=_LOOKAHEAD_DAYS)).isoformat(),
        }
        try:
            async with httpx.AsyncClient(base_url=self._market_data_url, timeout=_TIMEOUT_S) as client:
                resp = await client.get("/api/v1/equity-calendar/earnings", params=params)
                resp.raise_for_status()
                payload = resp.json()
        except Exception as exc:  # noqa: BLE001 — surfaced as 503 by the caller
            raise EarningsContextError(f"the earnings agenda is unavailable: {exc}") from exc

        for row in payload.get("events") or []:
            if str(row.get("symbol", "")).upper() == symbol:
                return dict(row)
        return None

    async def _fetch_quarters(self, symbol: str) -> list[dict[str, Any]]:
        """Reported quarters. Absent history weakens the read; it does not stop it."""
        try:
            async with httpx.AsyncClient(base_url=self._market_data_url, timeout=_TIMEOUT_S) as client:
                resp = await client.get(f"/api/v1/equity-calendar/history/{symbol}")
                if resp.status_code == 404:
                    return []
                resp.raise_for_status()
                return list(resp.json().get("quarters") or [])
        except Exception:
            logger.warning("earnings_history_unavailable", symbol=symbol)
            return []

    async def _fetch_news(self, symbol: str) -> list[dict[str, Any]]:
        if self._news_store is None:
            return []
        try:
            return await self._news_store.list_articles(
                asset=symbol, limit=_NEWS_LIMIT, include_broad=False, before=None
            )
        except Exception:
            logger.warning("earnings_news_unavailable", symbol=symbol)
            return []
