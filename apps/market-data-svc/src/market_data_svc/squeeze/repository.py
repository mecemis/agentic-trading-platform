"""Bounded reads backing the squeeze surface.

All SQL lives here; ``logic`` stays pure. Three rules are enforced at this
layer because getting any of them wrong is silent rather than loud:

* **Always filter ``exchange``.** ``kline_taker_flow`` holds two exchanges
  (``binance`` perp and ``binance_spot``) and ``candles`` holds four, so an
  unfiltered join fans out and doubles every aggregate. The platform has been
  bitten by this twice; it is a house rule, not a preference.
* **Open interest is downsampled to the candle grid.** ``derivatives_metrics``
  is 5-minute; the read is hourly. The last observation in each hour is taken
  and its timestamp snapped to the bucket start, so ``logic`` can join OI to
  candles by ``open_time`` without a fuzzy match.
* **Liquidations come from their own venue.** They are Bybit while OI/funding
  are Binance (see the brief §5.2a). The venue is a parameter, never assumed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.squeeze.logic import FundingPoint, LiquidationTotals, OpenInterestPoint

#: Hourly open interest + positioning. DISTINCT ON takes the last 5-minute
#: observation inside each hour; the bucket start becomes the row's timestamp so
#: it lines up with candle ``open_time``.
_OI_SQL = text(
    """
    SELECT DISTINCT ON (time_bucket('1 hour', ts))
           time_bucket('1 hour', ts) AS bucket,
           oi_base,
           oi_usd,
           circulating_supply,
           toptrader_ls_position,
           global_ls_account,
           taker_ls_vol_ratio
    FROM market_data.derivatives_metrics
    WHERE exchange = :exchange
      AND symbol = :symbol
      AND ts >= :since
      AND ts < :until
    ORDER BY time_bucket('1 hour', ts), ts DESC
    """
)

_FUNDING_SQL = text(
    """
    SELECT funding_time, funding_rate
    FROM market_data.funding_rates
    WHERE exchange = :exchange
      AND symbol = :symbol
      AND funding_time >= :since
      AND funding_time < :until
    ORDER BY funding_time
    """
)

_LIQUIDATION_SQL = text(
    """
    SELECT liquidated_position, COALESCE(SUM(quote_qty), 0) AS notional
    FROM market_data.liquidations
    WHERE exchange = :exchange
      AND symbol = :symbol
      AND ts >= :since
    GROUP BY liquidated_position
    """
)

#: Latest scored snapshot per symbol for one direction — what the ranked table
#: reads. DISTINCT ON keeps it a single index scan rather than a per-symbol
#: correlated subquery.
_LATEST_SCORES_SQL = text(
    """
    SELECT DISTINCT ON (symbol)
           symbol, ts, direction, score, band, p_squeeze_24h, p_squeeze_72h,
           model_version, calibrated, evidence
    FROM market_data.squeeze_scores
    WHERE exchange = :exchange
      AND direction = :direction
      AND ts >= :since
    ORDER BY symbol, ts DESC
    """
)

_INSERT_SCORE_SQL = text(
    """
    INSERT INTO market_data.squeeze_scores
        (ts, exchange, symbol, direction, score, band, p_squeeze_24h, p_squeeze_72h,
         model_version, calibrated, evidence)
    VALUES (:ts, :exchange, :symbol, :direction, :score, :band, :p_squeeze_24h, :p_squeeze_72h,
            :model_version, :calibrated, CAST(:evidence AS jsonb))
    ON CONFLICT (exchange, symbol, direction, ts) DO UPDATE SET
        score = EXCLUDED.score,
        band = EXCLUDED.band,
        p_squeeze_24h = EXCLUDED.p_squeeze_24h,
        p_squeeze_72h = EXCLUDED.p_squeeze_72h,
        model_version = EXCLUDED.model_version,
        calibrated = EXCLUDED.calibrated,
        evidence = EXCLUDED.evidence
    """
)


def _as_float(value: Any) -> float | None:
    """NUMERIC arrives as Decimal; the pure layer wants plain floats."""
    return None if value is None else float(value)


async def fetch_open_interest(
    executor: AsyncExecutor,
    *,
    symbol: str,
    exchange: str,
    since: datetime,
    until: datetime,
) -> list[OpenInterestPoint]:
    """Hourly OI + positioning points, ascending."""
    result = await executor.execute(_OI_SQL, {"symbol": symbol, "exchange": exchange, "since": since, "until": until})
    points = [
        OpenInterestPoint(
            ts=row.bucket,
            # NOT coerced to 0.0. A derivatives poll can write a row carrying
            # positioning but no open interest, and "or 0.0" turned that gap
            # into a real reading of zero — which downstream read as open
            # interest having vanished (-100% over 24h) and, on the next bar,
            # as the entire book being freshly opened (4.3x the modelled fuel).
            oi_base=_as_float(row.oi_base),
            oi_usd=_as_float(row.oi_usd),
            circulating_supply=_as_float(row.circulating_supply),
            toptrader_ls_position=_as_float(row.toptrader_ls_position),
            global_ls_account=_as_float(row.global_ls_account),
            taker_ls_vol_ratio=_as_float(row.taker_ls_vol_ratio),
        )
        for row in result
    ]
    points.sort(key=lambda p: p.ts)
    return points


async def fetch_funding(
    executor: AsyncExecutor,
    *,
    symbol: str,
    exchange: str,
    since: datetime,
    until: datetime,
) -> list[FundingPoint]:
    """Realised funding payments, ascending."""
    result = await executor.execute(
        _FUNDING_SQL, {"symbol": symbol, "exchange": exchange, "since": since, "until": until}
    )
    return [FundingPoint(ts=row.funding_time, rate=float(row.funding_rate)) for row in result]


async def fetch_liquidation_totals(
    executor: AsyncExecutor,
    *,
    symbol: str,
    exchange: str,
    since: datetime,
) -> LiquidationTotals:
    """Realised liquidation notional since ``since``, split by dead position.

    Returns zeros when the symbol is not listed on the liquidation venue — a
    legitimate outcome (venue coverage differs from Binance's) that must read as
    "no evidence", never as an error.
    """
    result = await executor.execute(_LIQUIDATION_SQL, {"symbol": symbol, "exchange": exchange, "since": since})
    totals = {row.liquidated_position: float(row.notional) for row in result}
    return LiquidationTotals(short_usd=totals.get("short", 0.0), long_usd=totals.get("long", 0.0))


async def fetch_latest_scores(
    executor: AsyncExecutor,
    *,
    exchange: str,
    direction: str,
    since: datetime,
) -> list[dict[str, Any]]:
    """Most recent snapshot per symbol, newest-first by score."""
    result = await executor.execute(_LATEST_SCORES_SQL, {"exchange": exchange, "direction": direction, "since": since})
    rows = [
        {
            "symbol": row.symbol,
            "ts": row.ts,
            "direction": row.direction,
            "score": float(row.score),
            "band": row.band,
            "p_squeeze_24h": _as_float(row.p_squeeze_24h),
            "p_squeeze_72h": _as_float(row.p_squeeze_72h),
            "model_version": row.model_version,
            "calibrated": row.calibrated,
            "evidence": row.evidence,
        }
        for row in result
    ]
    rows.sort(key=lambda r: r["score"], reverse=True)
    return rows


async def insert_scores(executor: AsyncExecutor, rows: list[dict[str, Any]]) -> int:
    """Persist a batch of snapshots. Returns rows attempted."""
    if not rows:
        return 0
    await executor.execute(_INSERT_SCORE_SQL, rows)
    return len(rows)


def default_window(now: datetime, *, hours: int) -> tuple[datetime, datetime]:
    """Trailing window ending at ``now``, floored to the hour."""
    until = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return until - timedelta(hours=hours), until
