"""Reads and writes for the market-regime layer."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor

_UPSERT_INDEX = text(
    """
    INSERT INTO market_data.market_index_daily (market, symbol, trade_date, close, ingested_at)
    VALUES (:market, :symbol, :trade_date, :close, :now)
    ON CONFLICT (market, symbol, trade_date) DO UPDATE SET
        close = EXCLUDED.close, ingested_at = EXCLUDED.ingested_at
    """
)

_INDEX_CLOSES = text(
    """
    SELECT trade_date, close
    FROM market_data.market_index_daily
    WHERE market = :market AND symbol = :symbol AND trade_date <= :as_of
    ORDER BY trade_date
    """
)

_INDEX_LAST_DATE = text(
    "SELECT max(trade_date) FROM market_data.market_index_daily WHERE market = :market AND symbol = :symbol"
)

#: SPY's adjusted closes stand in for the S&P 500. It is a total-return series
#: rather than the price index, so it drifts above the published index over
#: years — which does not matter for a trend read, where both series turn
#: together, and is stated on the row rather than left to be discovered.
_SPY_CLOSES = text(
    """
    SELECT trade_date, close
    FROM market_data.equity_daily_adjusted
    WHERE symbol = :symbol AND adjustment = 'all'
    ORDER BY trade_date
    """
)

#: Breadth: how much of the ranked universe sits above its own 200-day average.
#: Read from the screen's own factor rather than recomputed, so the two numbers
#: can never disagree about what "above the average" means.
_BREADTH = text(
    """
    SELECT
        count(*) FILTER (WHERE above_200d > 0) AS above,
        count(*) FILTER (WHERE above_200d IS NOT NULL) AS measured
    FROM market_data.equity_value_scores
    WHERE market = :market AND as_of = :as_of AND passed_gates
    """
)

#: Market-level valuation. The weighted figure is the market's own earnings
#: yield (total earnings over total value); the median is the typical company's.
#: They diverge when a few giants dominate, and that divergence is informative,
#: so both are stored.
_VALUATION = text(
    """
    SELECT
        sum(net_income) FILTER (WHERE market_cap > 0) / NULLIF(sum(market_cap) FILTER (WHERE net_income IS NOT NULL), 0)
            AS weighted,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY s.earnings_yield) AS median,
        count(*) FILTER (WHERE s.earnings_yield IS NOT NULL) AS measured
    FROM market_data.equity_value_scores s
    LEFT JOIN LATERAL (
        SELECT f.net_income
        FROM market_data.equity_fundamentals_ltm f
        WHERE f.market = s.market AND f.symbol = s.symbol AND f.period_end = s.period_end
    ) f ON true
    WHERE s.market = :market AND s.as_of = :as_of AND s.passed_gates
    """
)

_BENCHMARKS = text(
    """
    SELECT as_of, periyod, benchmark_kod, getiri
    FROM market_data.fund_benchmarks
    WHERE benchmark_kod = ANY(:codes)
    """
)

_UPSERT_REGIME = text(
    """
    INSERT INTO market_data.market_regime (
        market, as_of, index_symbol, index_close, index_ma_200, index_above_ma_pct,
        index_return_12m, trend, breadth_above_200d, breadth_measured,
        earnings_yield_weighted, earnings_yield_median, valuation_measured,
        risk_free_rate, risk_free_source, equity_risk_premium,
        inflation_rate, real_risk_free_rate, risk_budget, risk_budget_reason, computed_at
    ) VALUES (
        :market, :as_of, :index_symbol, :index_close, :index_ma_200, :index_above_ma_pct,
        :index_return_12m, :trend, :breadth_above_200d, :breadth_measured,
        :earnings_yield_weighted, :earnings_yield_median, :valuation_measured,
        :risk_free_rate, :risk_free_source, :equity_risk_premium,
        :inflation_rate, :real_risk_free_rate, :risk_budget, :risk_budget_reason, :now
    )
    ON CONFLICT (market, as_of) DO UPDATE SET
        index_symbol = EXCLUDED.index_symbol, index_close = EXCLUDED.index_close,
        index_ma_200 = EXCLUDED.index_ma_200, index_above_ma_pct = EXCLUDED.index_above_ma_pct,
        index_return_12m = EXCLUDED.index_return_12m, trend = EXCLUDED.trend,
        breadth_above_200d = EXCLUDED.breadth_above_200d, breadth_measured = EXCLUDED.breadth_measured,
        earnings_yield_weighted = EXCLUDED.earnings_yield_weighted,
        earnings_yield_median = EXCLUDED.earnings_yield_median,
        valuation_measured = EXCLUDED.valuation_measured,
        risk_free_rate = EXCLUDED.risk_free_rate, risk_free_source = EXCLUDED.risk_free_source,
        equity_risk_premium = EXCLUDED.equity_risk_premium,
        inflation_rate = EXCLUDED.inflation_rate, real_risk_free_rate = EXCLUDED.real_risk_free_rate,
        risk_budget = EXCLUDED.risk_budget, risk_budget_reason = EXCLUDED.risk_budget_reason,
        computed_at = EXCLUDED.computed_at
    """
)

_LATEST = text(
    """
    SELECT DISTINCT ON (market) *
    FROM market_data.market_regime
    ORDER BY market, as_of DESC
    """
)

_HISTORY = text(
    """
    SELECT * FROM market_data.market_regime
    WHERE market = :market
    ORDER BY as_of DESC
    LIMIT :limit
    """
)


async def upsert_index(executor: AsyncExecutor, rows: list[dict[str, Any]], *, now: datetime) -> int:
    if not rows:
        return 0
    await executor.execute(_UPSERT_INDEX, [{**row, "now": now} for row in rows])
    return len(rows)


async def index_closes(executor: AsyncExecutor, *, market: str, symbol: str, as_of: date) -> list[float]:
    result = await executor.execute(_INDEX_CLOSES, {"market": market, "symbol": symbol, "as_of": as_of})
    return [float(row[1]) for row in result.fetchall()]


async def index_last_date(executor: AsyncExecutor, *, market: str, symbol: str) -> date | None:
    value = (await executor.execute(_INDEX_LAST_DATE, {"market": market, "symbol": symbol})).scalar()
    return value if isinstance(value, date) else None


async def spy_closes(executor: AsyncExecutor, *, symbol: str = "SPY") -> list[tuple[date, float]]:
    result = await executor.execute(_SPY_CLOSES, {"symbol": symbol})
    return [(row[0], float(row[1])) for row in result.fetchall()]


async def breadth(executor: AsyncExecutor, *, market: str, as_of: date) -> tuple[float | None, int]:
    row = (await executor.execute(_BREADTH, {"market": market, "as_of": as_of})).fetchone()
    if row is None or not row[1]:
        return None, 0
    return row[0] / row[1], int(row[1])


async def valuation(executor: AsyncExecutor, *, market: str, as_of: date) -> dict[str, Any]:
    row = (await executor.execute(_VALUATION, {"market": market, "as_of": as_of})).fetchone()
    if row is None:
        return {"weighted": None, "median": None, "measured": 0}
    return dict(row._mapping)


async def benchmarks(executor: AsyncExecutor, *, codes: list[str]) -> list[dict[str, Any]]:
    result = await executor.execute(_BENCHMARKS, {"codes": codes})
    return [dict(row._mapping) for row in result.fetchall()]


async def upsert_regime(executor: AsyncExecutor, row: dict[str, Any], *, now: datetime) -> None:
    await executor.execute(_UPSERT_REGIME, {**row, "now": now})


async def latest(executor: AsyncExecutor) -> list[dict[str, Any]]:
    result = await executor.execute(_LATEST)
    return [dict(row._mapping) for row in result.fetchall()]


async def history(executor: AsyncExecutor, *, market: str, limit: int = 180) -> list[dict[str, Any]]:
    result = await executor.execute(_HISTORY, {"market": market, "limit": limit})
    return [dict(row._mapping) for row in result.fetchall()]
