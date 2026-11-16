"""Reads and writes for the derived fundamentals layer."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor

#: Every BIST statement line for the companies the mapping can read. Banks are
#: excluded here rather than in the builder so the expensive read never happens.
_BIST_LINES = text(
    """
    SELECT f.ticker, f.yil, f.donem_ay, f.grup, f.kalem_kodu, f.deger, f.donem
    FROM market_data.bist_financials f
    JOIN market_data.bist_instruments i ON i.ticker = f.ticker
    WHERE f.grup = :grup
      AND i.islem_goruyor
      -- CAST, not ``:ticker::text``: asyncpg cannot infer the type of a NULL
      -- parameter, and the ``::`` form is mis-parsed as part of the bind name.
      AND (CAST(:ticker AS text) IS NULL OR f.ticker = CAST(:ticker AS text))
      AND f.kalem_kodu = ANY(:codes)
    ORDER BY f.ticker, f.donem
    """
)

#: US facts, reduced to the newest filing per (tag, period). Restatements are
#: kept in the store; the current view takes the latest, and a point-in-time
#: rebuild passes an ``as_of`` here instead.
#:
#: ``first_filed`` is computed with a WINDOW rather than taken from the surviving
#: row, and that is not a stylistic choice. Postgres evaluates window functions
#: BEFORE ``DISTINCT ON``, so the window still sees every restatement; the
#: surviving row is by construction the newest one. Reading the first-known date
#: off it produced "Apple's FY2024 was not knowable until 2025-10-31" — a year
#: late, because a later 10-Q repeats the prior year and became the survivor.
_US_FACTS = text(
    """
    SELECT DISTINCT ON (t.symbol, f.tag, f.unit, COALESCE(f.period_start, '0001-01-01'::date), f.period_end)
        t.symbol, f.tag, f.unit, f.period_start, f.period_end, f.filed,
        min(f.filed) OVER (PARTITION BY t.symbol, f.period_end) AS first_filed,
        f.val
    FROM market_data.us_fundamentals f
    JOIN market_data.sec_tickers t ON t.cik = f.cik
    JOIN market_data.equity_universe u ON u.symbol = t.symbol
    WHERE NOT u.is_etf
      AND (CAST(:symbols AS text[]) IS NULL OR t.symbol = ANY(CAST(:symbols AS text[])))
      AND f.tag = ANY(:tags)
      AND (CAST(:as_of AS date) IS NULL OR f.filed <= CAST(:as_of AS date))
    ORDER BY t.symbol, f.tag, f.unit, COALESCE(f.period_start, '0001-01-01'::date), f.period_end,
             f.filed DESC, f.accn DESC
    """
)

_SESSIONS = text(
    """
    SELECT symbol, trade_date
    FROM market_data.equity_daily_adjusted
    WHERE adjustment = 'all'
    ORDER BY symbol, trade_date
    """
)

_UPSERT_METRICS = text(
    """
    INSERT INTO market_data.equity_fundamentals_ltm (
        market, symbol, period_end, available_from, available_from_estimated, currency, source,
        revenue, gross_profit, operating_income, net_income, depreciation_amortisation,
        interest_expense, operating_cash_flow, capex, ebitda, free_cash_flow,
        assets, assets_current, liabilities_current, equity, cash, inventory,
        debt_total, net_debt, shares_outstanding, paid_in_capital, fx_net_position,
        roa, roe, gross_margin, operating_margin, asset_turnover, current_ratio,
        accruals, gross_profit_to_assets, net_debt_to_ebitda, interest_cover, f_score, computed_at
    ) VALUES (
        :market, :symbol, :period_end, :available_from, :available_from_estimated, :currency, :source,
        :revenue, :gross_profit, :operating_income, :net_income, :depreciation_amortisation,
        :interest_expense, :operating_cash_flow, :capex, :ebitda, :free_cash_flow,
        :assets, :assets_current, :liabilities_current, :equity, :cash, :inventory,
        :debt_total, :net_debt, :shares_outstanding, :paid_in_capital, :fx_net_position,
        :roa, :roe, :gross_margin, :operating_margin, :asset_turnover, :current_ratio,
        :accruals, :gross_profit_to_assets, :net_debt_to_ebitda, :interest_cover, :f_score, :now
    )
    ON CONFLICT (market, symbol, period_end) DO UPDATE SET
        available_from = EXCLUDED.available_from,
        available_from_estimated = EXCLUDED.available_from_estimated,
        currency = EXCLUDED.currency,
        source = EXCLUDED.source,
        revenue = EXCLUDED.revenue,
        gross_profit = EXCLUDED.gross_profit,
        operating_income = EXCLUDED.operating_income,
        net_income = EXCLUDED.net_income,
        depreciation_amortisation = EXCLUDED.depreciation_amortisation,
        interest_expense = EXCLUDED.interest_expense,
        operating_cash_flow = EXCLUDED.operating_cash_flow,
        capex = EXCLUDED.capex,
        ebitda = EXCLUDED.ebitda,
        free_cash_flow = EXCLUDED.free_cash_flow,
        assets = EXCLUDED.assets,
        assets_current = EXCLUDED.assets_current,
        liabilities_current = EXCLUDED.liabilities_current,
        equity = EXCLUDED.equity,
        cash = EXCLUDED.cash,
        inventory = EXCLUDED.inventory,
        debt_total = EXCLUDED.debt_total,
        net_debt = EXCLUDED.net_debt,
        shares_outstanding = EXCLUDED.shares_outstanding,
        paid_in_capital = EXCLUDED.paid_in_capital,
        fx_net_position = EXCLUDED.fx_net_position,
        roa = EXCLUDED.roa,
        roe = EXCLUDED.roe,
        gross_margin = EXCLUDED.gross_margin,
        operating_margin = EXCLUDED.operating_margin,
        asset_turnover = EXCLUDED.asset_turnover,
        current_ratio = EXCLUDED.current_ratio,
        accruals = EXCLUDED.accruals,
        gross_profit_to_assets = EXCLUDED.gross_profit_to_assets,
        net_debt_to_ebitda = EXCLUDED.net_debt_to_ebitda,
        interest_cover = EXCLUDED.interest_cover,
        f_score = EXCLUDED.f_score,
        computed_at = EXCLUDED.computed_at
    """
)

_UPSERT_INTEGRITY = text(
    """
    INSERT INTO market_data.equity_series_integrity
        (market, symbol, usable_from, series_from, max_gap_days, break_count, checked_at)
    VALUES (:market, :symbol, :usable_from, :series_from, :max_gap_days, :break_count, :now)
    ON CONFLICT (market, symbol) DO UPDATE SET
        usable_from = EXCLUDED.usable_from,
        series_from = EXCLUDED.series_from,
        max_gap_days = EXCLUDED.max_gap_days,
        break_count = EXCLUDED.break_count,
        checked_at = EXCLUDED.checked_at
    """
)

_SUMMARY = text(
    """
    SELECT market,
           count(DISTINCT symbol) AS companies,
           count(*) AS periods,
           min(period_end) AS first_period,
           max(period_end) AS last_period,
           count(*) FILTER (WHERE f_score IS NOT NULL) AS scored
    FROM market_data.equity_fundamentals_ltm
    GROUP BY market
    ORDER BY market
    """
)

_LATEST = text(
    """
    SELECT DISTINCT ON (symbol) *
    FROM market_data.equity_fundamentals_ltm
    WHERE market = :market
      AND (CAST(:as_of AS date) IS NULL OR available_from <= CAST(:as_of AS date))
    ORDER BY symbol, period_end DESC
    """
)

_FOR_SYMBOL = text(
    """
    SELECT *
    FROM market_data.equity_fundamentals_ltm
    WHERE market = :market AND symbol = :symbol
    ORDER BY period_end DESC
    """
)

_US_SYMBOLS = text(
    """
    SELECT DISTINCT t.symbol
    FROM market_data.sec_tickers t
    JOIN market_data.equity_universe u ON u.symbol = t.symbol
    JOIN market_data.us_fundamentals f ON f.cik = t.cik
    WHERE NOT u.is_etf
    ORDER BY t.symbol
    """
)

_RECYCLED = text(
    """
    SELECT market, symbol, series_from, usable_from, max_gap_days, break_count
    FROM market_data.equity_series_integrity
    WHERE break_count > 0
    ORDER BY max_gap_days DESC
    """
)


async def bist_lines(
    executor: AsyncExecutor, *, grup: str, codes: list[str], ticker: str | None = None
) -> list[dict[str, Any]]:
    result = await executor.execute(_BIST_LINES, {"grup": grup, "codes": codes, "ticker": ticker})
    return [dict(row._mapping) for row in result.fetchall()]


async def us_facts(
    executor: AsyncExecutor, *, tags: list[str], symbols: list[str] | None = None, as_of: date | None = None
) -> list[dict[str, Any]]:
    """Facts for a batch of symbols. Batched by the caller, not fetched whole:
    the store holds 5.9M facts and pulling them all into one list is gigabytes
    of Python objects for no benefit — each company is derived independently."""
    result = await executor.execute(_US_FACTS, {"tags": tags, "symbols": symbols, "as_of": as_of})
    return [dict(row._mapping) for row in result.fetchall()]


async def us_symbols(executor: AsyncExecutor) -> list[str]:
    result = await executor.execute(_US_SYMBOLS)
    return [row[0] for row in result.fetchall()]


async def sessions_by_symbol(executor: AsyncExecutor) -> dict[str, list[date]]:
    result = await executor.execute(_SESSIONS)
    out: dict[str, list[date]] = {}
    for symbol, trade_date in result.fetchall():
        out.setdefault(symbol, []).append(trade_date)
    return out


async def upsert_metrics(executor: AsyncExecutor, rows: list[dict[str, Any]], *, now: datetime) -> int:
    if not rows:
        return 0
    await executor.execute(_UPSERT_METRICS, [{**row, "now": now} for row in rows])
    return len(rows)


async def upsert_integrity(executor: AsyncExecutor, rows: list[dict[str, Any]], *, now: datetime) -> int:
    if not rows:
        return 0
    await executor.execute(_UPSERT_INTEGRITY, [{**row, "now": now} for row in rows])
    return len(rows)


async def summary(executor: AsyncExecutor) -> list[dict[str, Any]]:
    result = await executor.execute(_SUMMARY)
    return [dict(row._mapping) for row in result.fetchall()]


async def latest(executor: AsyncExecutor, *, market: str, as_of: date | None = None) -> list[dict[str, Any]]:
    result = await executor.execute(_LATEST, {"market": market, "as_of": as_of})
    return [dict(row._mapping) for row in result.fetchall()]


async def for_symbol(executor: AsyncExecutor, *, market: str, symbol: str) -> list[dict[str, Any]]:
    result = await executor.execute(_FOR_SYMBOL, {"market": market, "symbol": symbol})
    return [dict(row._mapping) for row in result.fetchall()]


async def recycled_symbols(executor: AsyncExecutor) -> list[dict[str, Any]]:
    result = await executor.execute(_RECYCLED)
    return [dict(row._mapping) for row in result.fetchall()]
