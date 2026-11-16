"""Versioned candle chart API for the dashboard.

``GET /api/v1/candles`` — one page of OHLCV candles for (exchange,
symbol, interval), cursor-paginated backwards in time. All timestamps
are UTC; candles are ascending by open_time; ``t`` is epoch seconds
(the format lightweight-charts consumes directly).

``GET /api/v1/candles/meta`` — per-series coverage for the symbol /
interval pickers, TTL-cached because the underlying group-by scans the
whole hypertable (~1.6s).

The legacy unversioned ``/candles/{symbol}`` route (no exchange filter,
no range) is left untouched for existing consumers.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from market_data_svc.candle_query import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    SUPPORTED_INTERVALS,
    CandlePage,
    CandleQueryError,
    SeriesCoverage,
    build_query,
    evaluate_series_freshness,
    fetch_candles,
    fetch_meta,
)
from market_data_svc.market_session import build_session_state
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger
from platform_observability.metrics import (
    candle_queries_total,
    candle_query_duration_seconds,
)

logger = get_logger(__name__)

router = APIRouter(tags=["candles"])

_SERVICE = "market-data-svc"
_META_CACHE_TTL_SECONDS = 600.0


class MetaCache:
    """Single-entry TTL cache for the coverage listing.

    The lock also serializes concurrent cold-cache requests so only one
    of them pays for the full-table group-by.
    """

    def __init__(self, ttl_seconds: float) -> None:
        self._ttl_seconds = ttl_seconds
        self._lock = asyncio.Lock()
        self._loaded_at: datetime | None = None
        self._series: list[SeriesCoverage] = []

    async def get(self, loader: Callable[[], Awaitable[list[SeriesCoverage]]]) -> tuple[list[SeriesCoverage], bool]:
        """Return (series, served_from_cache)."""
        async with self._lock:
            now = get_clock().now()
            if self._loaded_at is not None and (now - self._loaded_at).total_seconds() < self._ttl_seconds:
                return self._series, True
            series = await loader()
            self._series = series
            self._loaded_at = now
            return series, False

    def clear(self) -> None:
        self._loaded_at = None
        self._series = []


meta_cache = MetaCache(_META_CACHE_TTL_SECONDS)


def _isoformat(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _envelope(
    page: CandlePage, *, symbol: str, exchange: str, interval: str, from_time: datetime | None, to_time: datetime | None
) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "exchange": exchange,
        "interval": interval,
        "from": _isoformat(from_time),
        "to": _isoformat(to_time),
        "source": page.source,
        "source_interval": page.source_interval,
        "count": len(page.candles),
        "has_more": page.has_more,
        "next_before": _isoformat(page.next_before),
        "candles": [
            {
                "t": int(c.open_time.timestamp()),
                "o": c.open,
                "h": c.high,
                "l": c.low,
                "c": c.close,
                "v": c.volume,
                "qv": c.quote_volume,
                "n": c.trade_count,
            }
            for c in page.candles
        ],
    }


@router.get(
    "/api/v1/candles",
    summary="OHLCV candles for charting",
    description=(
        "One page of candles, ascending by UTC open_time, at most `limit` rows "
        "ending strictly before `to` (default: now). Pass `next_before` back as "
        "`to` to page into older history; an empty page is the end of data. "
        "15m/4h/1d are aggregated on the fly from stored 1m/1h candles — only "
        "fully-elapsed, fully-covered buckets are returned. Gaps in ingestion "
        "are passed through, not filled."
    ),
)
async def get_candles(
    symbol: str = Query(description="Platform symbol, e.g. BTC-USDT"),
    exchange: str = Query(default="binance", description="Exchange feed (binance, binance_spot)"),
    interval: str = Query(default="5m", description="1m, 5m, 15m, 1h, 4h or 1d"),
    from_time: datetime | None = Query(default=None, alias="from", description="Inclusive UTC lower bound"),
    to_time: datetime | None = Query(default=None, alias="to", description="Exclusive UTC upper bound"),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Max candles per page"),
) -> dict[str, Any]:
    try:
        query = build_query(
            symbol=symbol,
            exchange=exchange,
            interval=interval,
            from_time=from_time,
            to_time=to_time,
            limit=limit,
        )
    except CandleQueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    clock = get_clock()
    started = clock.now()
    try:
        async with get_session() as session:
            page = await fetch_candles(session, query, now=started)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc

    duration_s = (clock.now() - started).total_seconds()
    candle_queries_total.labels(
        service=_SERVICE,
        interval=query.interval,
        source=page.source,
        fallback=str(page.fallback_used).lower(),
    ).inc()
    candle_query_duration_seconds.labels(service=_SERVICE, source=page.source).observe(duration_s)
    logger.info(
        "candle_query_served",
        symbol=query.symbol,
        exchange=query.exchange,
        interval=query.interval,
        rows=len(page.candles),
        has_more=page.has_more,
        fallback_used=page.fallback_used,
        duration_ms=round(duration_s * 1000, 1),
    )

    return _envelope(
        page,
        symbol=query.symbol,
        exchange=query.exchange,
        interval=query.interval,
        from_time=query.from_time,
        to_time=query.to_time,
    )


@router.get(
    "/api/v1/candles/session",
    summary="Venue trading-session state (session chip + delay badge)",
    description=(
        "Calendar-derived session facts for one venue: open/closed state, "
        "today's session bounds (early closes included), previous close / "
        "next open anchors, and the structural data-feed delay. Crypto "
        "venues answer as 24/7 with zero delay."
    ),
)
async def get_session_state(
    exchange: str = Query(default="binance", max_length=32, description="Venue, e.g. binance or alpaca"),
) -> dict[str, Any]:
    return build_session_state(exchange.strip(), get_clock().now())


@router.get(
    "/api/v1/candles/meta",
    summary="Stored candle coverage per (exchange, symbol, interval)",
    description=(
        "Coverage of the stored candle series, for populating symbol and "
        "interval pickers. Aggregated intervals (15m/4h/1d) are available "
        "wherever their source interval is listed. Cached for 10 minutes."
    ),
)
async def get_candles_meta() -> dict[str, Any]:
    async def _load() -> list[SeriesCoverage]:
        async with get_session() as session:
            return await fetch_meta(session)

    try:
        series, cached = await meta_cache.get(_load)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc

    # Freshness is computed per request from the cached coverage (E1.6):
    # the facts (last_open_time) cache for 10 min, the session-aware
    # verdict never does — a weekend can't mark an equity series stale.
    now = get_clock().now()

    def _series_entry(s: SeriesCoverage) -> dict[str, Any]:
        freshness = evaluate_series_freshness(s, now=now)
        return {
            "exchange": s.exchange,
            "symbol": s.symbol,
            "interval": s.interval,
            "first_open_time": s.first_open_time.isoformat(),
            "last_open_time": s.last_open_time.isoformat(),
            "candle_count": s.candle_count,
            "staleness_seconds": round(freshness.staleness_seconds, 1),
            "stale": freshness.stale,
        }

    return {
        "generated_at": now.isoformat(),
        "cached": cached,
        "supported_intervals": [
            {
                "interval": spec.name,
                "source": "native" if spec.source_interval is None else "aggregate",
                "source_interval": spec.source_interval,
            }
            for spec in SUPPORTED_INTERVALS.values()
        ],
        "series": [_series_entry(s) for s in series],
    }
