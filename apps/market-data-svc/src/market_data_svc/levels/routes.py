"""Versioned levels API for the dashboard charts.

``GET /api/v1/levels`` — support/resistance levels, accumulation/
distribution zones, floor pivots and a deterministic trend bias for one
(exchange, symbol, interval), computed on request from stored candles.
Same observation-only posture as the watchlist: bounded hypertable
reads, no exchange calls, no events. Timestamps in the response use
epoch seconds (``t`` suffix), matching the candle chart API.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from market_data_svc.candle_query import (
    MAX_LIMIT,
    CandleQueryError,
    CandleRow,
    build_query,
    fetch_candles,
)
from market_data_svc.levels.logic import (
    MIN_CANDLES,
    LevelsComputationError,
    LevelsResult,
    compute_levels,
)
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/levels", tags=["levels"])

DEFAULT_LOOKBACK = 500
#: 1h source rows for pivots: 600h ≈ 25 days covers the prior ISO week
#: (up to 14 days back) with margin, so weekly pivots never miss data.
_PIVOT_SOURCE_LIMIT = 600


def _epoch(value: datetime) -> int:
    return int(value.timestamp())


def _envelope(
    result: LevelsResult, *, symbol: str, exchange: str, interval: str, lookback: int, candle_count: int
) -> dict[str, Any]:
    pivots: dict[str, Any] | None = None
    if result.pivots is not None:
        pivots = {
            "period": result.pivots.period,
            "period_start_t": _epoch(result.pivots.period_start),
            "pp": result.pivots.pp,
            "r1": result.pivots.r1,
            "r2": result.pivots.r2,
            "r3": result.pivots.r3,
            "s1": result.pivots.s1,
            "s2": result.pivots.s2,
            "s3": result.pivots.s3,
        }
    return {
        "symbol": symbol,
        "exchange": exchange,
        "interval": interval,
        "lookback": lookback,
        "candle_count": candle_count,
        "computed_at": get_clock().now().isoformat(),
        "last_close": result.last_close,
        "atr": result.atr,
        "levels": [
            {
                "price": level.price,
                "kind": level.kind,
                "strength": level.strength,
                "touches": level.touches,
                "first_touch_t": _epoch(level.first_touch),
                "last_touch_t": _epoch(level.last_touch),
            }
            for level in result.levels
        ],
        "zones": [
            {"kind": zone.kind, "low": zone.low, "high": zone.high, "level_price": zone.level_price}
            for zone in result.zones
        ],
        "pivots": pivots,
        "bias": {
            "direction": result.bias.direction,
            "score": result.bias.score,
            "notes": list(result.bias.notes),
        },
    }


@router.get(
    "",
    summary="Support/resistance levels, zones, pivots and bias for charting",
    description=(
        "Computed on request from stored candles: fractal swing points "
        "clustered into levels (strength = touches + recency), the strongest "
        "levels widened into accumulation/distribution zones by a fraction of "
        "ATR, classic floor pivots from the prior completed UTC day (week for "
        "1d charts) built from 1h source candles, and a deterministic trend "
        "bias (EMA alignment + swing structure + RSI). Purely informational — "
        "nothing here feeds trading decisions."
    ),
)
async def get_levels(
    symbol: str = Query(description="Platform symbol, e.g. BTC-USDT"),
    exchange: str = Query(default="binance", description="Exchange feed (binance, binance_spot)"),
    interval: str = Query(default="1h", description="1m, 5m, 15m, 1h, 4h or 1d"),
    lookback: int = Query(
        default=DEFAULT_LOOKBACK,
        ge=MIN_CANDLES,
        le=MAX_LIMIT,
        description="Candles analyzed at the chart interval",
    ),
) -> dict[str, Any]:
    try:
        main_query = build_query(symbol=symbol, exchange=exchange, interval=interval, limit=lookback)
        pivot_query = build_query(symbol=symbol, exchange=exchange, interval="1h", limit=_PIVOT_SOURCE_LIMIT)
    except CandleQueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    clock = get_clock()
    started = clock.now()
    try:
        async with get_session() as session:
            page = await fetch_candles(session, main_query, now=started)
            pivot_page = await fetch_candles(session, pivot_query, now=started)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc

    candles: list[CandleRow] = list(page.candles)
    try:
        result = compute_levels(candles, pivot_candles=list(pivot_page.candles), interval=main_query.interval)
    except LevelsComputationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    logger.info(
        "levels_computed",
        symbol=main_query.symbol,
        exchange=main_query.exchange,
        interval=main_query.interval,
        candles=len(candles),
        levels=len(result.levels),
        zones=len(result.zones),
        bias=result.bias.direction,
        duration_ms=round((clock.now() - started).total_seconds() * 1000, 1),
    )

    return _envelope(
        result,
        symbol=main_query.symbol,
        exchange=main_query.exchange,
        interval=main_query.interval,
        lookback=lookback,
        candle_count=len(candles),
    )
