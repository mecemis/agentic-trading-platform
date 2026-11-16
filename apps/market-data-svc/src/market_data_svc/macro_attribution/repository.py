"""Reads and writes for the macro-attribution layer."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor

_UPSERT_SERIES = text(
    """
    INSERT INTO market_data.macro_series (series, trade_date, value, source, ingested_at)
    VALUES (:series, :trade_date, :value, :source, :now)
    ON CONFLICT (series, trade_date) DO UPDATE SET
        value = EXCLUDED.value, source = EXCLUDED.source, ingested_at = EXCLUDED.ingested_at
    """
)

_SERIES_LAST_DATE = text("SELECT max(trade_date) FROM market_data.macro_series WHERE series = :series")

_SERIES = text(
    """
    SELECT trade_date, value
    FROM market_data.macro_series
    WHERE series = :series AND trade_date >= CAST(:since AS date)
    ORDER BY trade_date
    """
)

#: XU100's closes, already ingested by the regime layer. Read rather than
#: re-fetched so the market factor and the regime banner can never disagree
#: about what the index did.
_INDEX_SERIES = text(
    """
    SELECT trade_date, close
    FROM market_data.market_index_daily
    WHERE market = :market AND symbol = :symbol AND trade_date >= CAST(:since AS date)
    ORDER BY trade_date
    """
)

#: The energy proxy comes from the US adjusted store, on the 'all' basis: an
#: ETF's raw closes drop by its distribution on every ex-date, and those steps
#: would enter the regression as oil price moves that never happened.
_ETF_SERIES = text(
    """
    SELECT trade_date, close
    FROM market_data.equity_daily_adjusted
    WHERE symbol = :symbol AND adjustment = 'all' AND trade_date >= CAST(:since AS date)
    ORDER BY trade_date
    """
)

_BIST_CLOSES = text(
    """
    SELECT ticker AS symbol, tarih AS trade_date, kapanis AS close
    FROM market_data.bist_daily
    WHERE kapanis IS NOT NULL AND kapanis > 0 AND tarih >= CAST(:since AS date)
    ORDER BY ticker, tarih
    """
)

_UPSERT_BETAS = text(
    """
    INSERT INTO market_data.bist_factor_betas (
        symbol, as_of, window_sessions, observations,
        market_beta, oil_beta, fx_beta, market_se, oil_se, fx_se,
        r_squared, residual_vol, computed_at
    ) VALUES (
        :symbol, :as_of, :window_sessions, :observations,
        :market_beta, :oil_beta, :fx_beta, :market_se, :oil_se, :fx_se,
        :r_squared, :residual_vol, :now
    )
    ON CONFLICT (symbol, as_of, window_sessions) DO UPDATE SET
        observations = EXCLUDED.observations,
        market_beta = EXCLUDED.market_beta,
        oil_beta = EXCLUDED.oil_beta,
        fx_beta = EXCLUDED.fx_beta,
        market_se = EXCLUDED.market_se,
        oil_se = EXCLUDED.oil_se,
        fx_se = EXCLUDED.fx_se,
        r_squared = EXCLUDED.r_squared,
        residual_vol = EXCLUDED.residual_vol,
        computed_at = EXCLUDED.computed_at
    """
)

_LATEST_AS_OF = text("SELECT max(as_of) FROM market_data.bist_factor_betas")

_BETAS_FOR_SYMBOL = text(
    """
    SELECT window_sessions, observations, market_beta, oil_beta, fx_beta,
           market_se, oil_se, fx_se, r_squared, residual_vol, as_of
    FROM market_data.bist_factor_betas
    WHERE symbol = :symbol AND as_of = CAST(:as_of AS date)
    ORDER BY window_sessions
    """
)

_BETAS_AT = text(
    """
    SELECT symbol, window_sessions, observations, market_beta, oil_beta, fx_beta,
           market_se, oil_se, fx_se, r_squared, residual_vol
    FROM market_data.bist_factor_betas
    WHERE as_of = CAST(:as_of AS date) AND window_sessions = :window_sessions
    ORDER BY symbol
    """
)


async def upsert_series(
    session: AsyncExecutor, *, series: str, source: str, points: dict[date, float], now: datetime
) -> int:
    rows = [
        {"series": series, "trade_date": day, "value": value, "source": source, "now": now}
        for day, value in sorted(points.items())
    ]
    if rows:
        await session.execute(_UPSERT_SERIES, rows)
    return len(rows)


async def series_last_date(session: AsyncExecutor, *, series: str) -> date | None:
    value = (await session.execute(_SERIES_LAST_DATE, {"series": series})).scalar()
    return value if isinstance(value, date) else None


async def macro_series(session: AsyncExecutor, *, series: str, since: date) -> list[tuple[date, float]]:
    result = await session.execute(_SERIES, {"series": series, "since": since})
    return [(row.trade_date, float(row.value)) for row in result]


async def index_series(session: AsyncExecutor, *, market: str, symbol: str, since: date) -> list[tuple[date, float]]:
    result = await session.execute(_INDEX_SERIES, {"market": market, "symbol": symbol, "since": since})
    return [(row.trade_date, float(row.close)) for row in result]


async def etf_series(session: AsyncExecutor, *, symbol: str, since: date) -> list[tuple[date, float]]:
    result = await session.execute(_ETF_SERIES, {"symbol": symbol, "since": since})
    return [(row.trade_date, float(row.close)) for row in result]


async def bist_closes(session: AsyncExecutor, *, since: date) -> dict[str, list[tuple[date, float]]]:
    """Every BIST share's closes since a date, grouped by ticker.

    One query for the whole market rather than one per symbol: at ~800 tickers
    the round trips cost more than the rows.
    """
    result = await session.execute(_BIST_CLOSES, {"since": since})
    out: dict[str, list[tuple[date, float]]] = {}
    for row in result:
        out.setdefault(row.symbol, []).append((row.trade_date, float(row.close)))
    return out


async def upsert_betas(session: AsyncExecutor, rows: list[dict[str, Any]]) -> int:
    if rows:
        await session.execute(_UPSERT_BETAS, rows)
    return len(rows)


async def latest_as_of(session: AsyncExecutor) -> date | None:
    value = (await session.execute(_LATEST_AS_OF)).scalar()
    return value if isinstance(value, date) else None


async def betas_for_symbol(session: AsyncExecutor, *, symbol: str, as_of: date) -> list[dict[str, Any]]:
    result = await session.execute(_BETAS_FOR_SYMBOL, {"symbol": symbol, "as_of": as_of})
    return [dict(row._mapping) for row in result]


async def betas_at(session: AsyncExecutor, *, as_of: date, window_sessions: int) -> list[dict[str, Any]]:
    result = await session.execute(_BETAS_AT, {"as_of": as_of, "window_sessions": window_sessions})
    return [dict(row._mapping) for row in result]
