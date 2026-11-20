"""Context gathering for the squeeze analysis: the scorer's own read + news.

Deliberately does NOT recompute anything. The evidence vector, the modelled
liquidation ladder and the calibrated probability all come from market-data-svc
``GET /api/v1/squeeze/{symbol}`` over HTTP — the same response the dashboard
renders. If this module derived its own numbers, the AI narrative and the table
the operator is looking at could disagree, and the operator would have no way to
tell which one was wrong.

Recent per-asset headlines are added as best-effort colour: a squeeze often has
a story attached, and knowing there is none is itself informative. Their absence
degrades the prompt, never the request.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import httpx

from llm_research_svc.news.store import PostgresNewsStore
from platform_observability import get_logger

logger = get_logger(__name__)

_SQUEEZE_TIMEOUT_S = 20.0
_NEWS_LIMIT = 6
#: Hard ceiling on a comparative read. Beyond this the prompt stops fitting a
#: small model's usable context and the comparison degrades into a list — and a
#: batch that silently drops symbols would be worse than one that refuses.
MAX_BATCH_SYMBOLS = 12
#: Batch members carry no news: a dozen headline blocks crowds out the evidence
#: the comparison is actually about. The single-symbol read still has it.
_BATCH_CONCURRENCY = 6


class SqueezeContextError(RuntimeError):
    """The symbol has no scoreable squeeze read (maps to HTTP 404)."""


@dataclass(frozen=True)
class SqueezeContext:
    """Everything the analyzer is allowed to reason from."""

    symbol: str
    exchange: str
    direction: str
    last_close: float
    score: float
    band: str
    heuristic_band: str | None
    probability: dict[str, Any]
    #: Conditional move size per horizon (market-data ``expected_move``). Sized
    #: separately from probability on purpose: one says whether, the other says
    #: how far, and the analyzer must not fuse them into an expected return.
    expected_move: dict[str, Any]
    #: The MEASURED tape: how much of the qualifying move has already happened
    #: and on what volume. Not a forecast — it is what the analyzer has to judge
    #: the probability against, because a setup whose move is nearly spent is a
    #: worse one, not a better one.
    tape: dict[str, Any]
    #: The MEASURED level plan — entry, stop, targets as prices. Handed to the
    #: model as its anchor so its own levels are a considered departure from a
    #: stated basis rather than a number it invented beside a price it saw once.
    plan: dict[str, Any]
    components: tuple[dict[str, Any], ...]
    features: dict[str, Any]
    fuel: dict[str, Any]
    gaps: tuple[str, ...]
    news: tuple[dict[str, Any], ...] = field(default_factory=tuple)


class SqueezeContextBuilder:
    """Fetches one symbol's squeeze read plus recent headlines."""

    def __init__(self, *, news_store: PostgresNewsStore, market_data_url: str) -> None:
        self._news_store = news_store
        self._market_data_url = market_data_url.rstrip("/")

    async def build(self, *, symbol: str, exchange: str, direction: str) -> SqueezeContext:
        payload = await self._fetch_read(symbol=symbol, exchange=exchange, direction=direction)
        news = await self._fetch_news(symbol)
        return self._to_context(payload, news=news)

    async def build_batch(self, *, symbols: list[str], exchange: str, direction: str) -> list[SqueezeContext]:
        """Fetch several symbols' reads concurrently for a comparative analysis.

        Symbols with no scoreable read are SKIPPED rather than failing the batch
        — a freshly listed perp in the operator's selection should not deny them
        the comparison of the others. The caller is told how many survived.
        """
        capped = symbols[:MAX_BATCH_SYMBOLS]
        semaphore = asyncio.Semaphore(_BATCH_CONCURRENCY)

        async def _one(symbol: str) -> SqueezeContext | None:
            async with semaphore:
                try:
                    payload = await self._fetch_read(symbol=symbol, exchange=exchange, direction=direction)
                except SqueezeContextError:
                    logger.info("squeeze_batch_symbol_skipped", symbol=symbol)
                    return None
            return self._to_context(payload, news=())

        results = await asyncio.gather(*(_one(s) for s in capped))
        return [c for c in results if c is not None]

    def _to_context(self, payload: dict[str, Any], *, news: tuple[dict[str, Any], ...]) -> SqueezeContext:
        return SqueezeContext(
            symbol=payload["symbol"],
            exchange=payload["exchange"],
            direction=payload["direction"],
            last_close=float(payload["last_close"]),
            score=float(payload["score"]),
            band=str(payload["band"]),
            heuristic_band=payload.get("heuristic_band"),
            probability=payload.get("probability") or {},
            expected_move=payload.get("expected_move") or {},
            tape=payload.get("tape") or {},
            plan=payload.get("plan") or {},
            components=tuple(payload.get("components") or ()),
            features=payload.get("features") or {},
            fuel=payload.get("fuel") or {},
            gaps=tuple(payload.get("gaps") or ()),
            news=news,
        )

    async def _fetch_read(self, *, symbol: str, exchange: str, direction: str) -> dict[str, Any]:
        url = f"{self._market_data_url}/api/v1/squeeze/{symbol}"
        try:
            async with httpx.AsyncClient(timeout=_SQUEEZE_TIMEOUT_S) as client:
                resp = await client.get(url, params={"exchange": exchange, "direction": direction})
        except httpx.HTTPError as exc:
            raise SqueezeContextError(f"market-data-svc unreachable: {exc}") from exc
        if resp.status_code == 404:
            raise SqueezeContextError(f"no squeeze read for {symbol} — not enough history")
        if resp.status_code >= 400:
            raise SqueezeContextError(f"squeeze read failed: {resp.status_code}")
        payload = resp.json()
        if not isinstance(payload, dict):
            raise SqueezeContextError("unexpected squeeze payload")
        return payload

    async def _fetch_news(self, symbol: str) -> tuple[dict[str, Any], ...]:
        """Best-effort headlines. A news outage must not fail the analysis."""
        base_asset = symbol.split("-")[0]
        try:
            articles = await self._news_store.list_articles(
                asset=base_asset, include_broad=True, limit=_NEWS_LIMIT, before=None
            )
        except Exception as exc:  # noqa: BLE001 — colour only, never a failure
            logger.warning("squeeze_analysis_news_fetch_failed", symbol=symbol, error=str(exc))
            return ()
        return tuple(articles)
