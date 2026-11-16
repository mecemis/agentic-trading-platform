"""Assembling one market's regime row.

The index series is ingested first because everything else is cheap and the
trend read is the only part that needs an external call.

BIST's index comes from İş Yatırım's chart endpoint — the same endpoint, the same
Referer trick and the same parser the share history uses, with the index code in
place of a ticker. The US index is SPY's stored adjusted closes, copied rather
than re-fetched.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from market_data_svc.bist.client import BistClient, BistFault
from market_data_svc.market_regime import rates, regime, repository
from platform_observability import get_logger

logger = get_logger(__name__)

#: What stands in for each market's index, and where it comes from.
BIST_INDEX = "XU100"
US_INDEX = "SPY"

#: Sessions in a trading year, for the twelve-month index return.
SESSIONS_12M = 252

#: How far back the index is fetched on a first pass. Enough for a 200-day
#: average with a year of context behind it.
INDEX_BACKFILL_DAYS = 1200

#: Re-asked every pass: the source revises recent sessions and a market holiday
#: leaves a gap that nothing else would fill.
INDEX_OVERLAP_DAYS = 10


async def ingest_bist_index(session: Any, client: BistClient, *, now: datetime) -> int:
    """XU100's daily closes, from the endpoint the share history already uses."""
    today = now.date()
    last = await repository.index_last_date(session, market="bist", symbol=BIST_INDEX)
    first = (last - timedelta(days=INDEX_OVERLAP_DAYS)) if last else today - timedelta(days=INDEX_BACKFILL_DAYS)
    try:
        points = await client.fetch_history(BIST_INDEX, first=first, last=today)
    except BistFault as exc:
        logger.warning("bist_index_fetch_failed", index=BIST_INDEX, error=str(exc))
        return 0
    rows = [
        {"market": "bist", "symbol": BIST_INDEX, "trade_date": when, "close": close}
        for when, close in points
        if close > 0
    ]
    written = await repository.upsert_index(session, rows, now=now)
    logger.info("bist_index_stored", index=BIST_INDEX, points=written)
    return written


async def ingest_us_index(session: Any, *, now: datetime) -> int:
    """SPY's stored adjusted closes, copied into the index table.

    Copied rather than read in place so both markets' trend reads come from one
    table with one shape. It is a total-return series, which drifts above the
    published S&P 500 over years and turns with it — fine for a trend, and said
    plainly on the row.
    """
    closes = await repository.spy_closes(session, symbol=US_INDEX)
    rows = [
        {"market": "us", "symbol": US_INDEX, "trade_date": when, "close": close} for when, close in closes if close > 0
    ]
    written = await repository.upsert_index(session, rows, now=now)
    logger.info("us_index_stored", index=US_INDEX, points=written)
    return written


async def build(
    session: Any,
    *,
    market: str,
    as_of: date,
    now: datetime,
    client: BistClient | None = None,
) -> dict[str, Any]:
    """One regime row: trend, breadth, valuation, risk-free, budget."""
    symbol = BIST_INDEX if market == "bist" else US_INDEX

    if market == "bist":
        if client is not None:
            await ingest_bist_index(session, client, now=now)
    else:
        await ingest_us_index(session, now=now)

    closes = await repository.index_closes(session, market=market, symbol=symbol, as_of=as_of)
    index_close = closes[-1] if closes else None
    index_ma = regime.moving_average(closes)
    index_return_12m: float | None = None
    if len(closes) > SESSIONS_12M and closes[-SESSIONS_12M - 1] > 0:
        index_return_12m = closes[-1] / closes[-SESSIONS_12M - 1] - 1.0

    breadth_value, breadth_measured = await repository.breadth(session, market=market, as_of=as_of)
    valuation = await repository.valuation(session, market=market, as_of=as_of)
    weighted = float(valuation["weighted"]) if valuation.get("weighted") is not None else None
    median = float(valuation["median"]) if valuation.get("median") is not None else None

    risk_free: rates.RiskFree | None = None
    inflation: float | None = None
    if market == "us":
        risk_free = await rates.fetch_us_risk_free(year=as_of.year)
        if risk_free is None:
            # A year that has only just started can have an empty file; the
            # previous year's last print is a better answer than none.
            risk_free = await rates.fetch_us_risk_free(year=as_of.year - 1)
    else:
        rows = await repository.benchmarks(session, codes=[rates.DEPOSIT_BENCHMARK, rates.INFLATION_BENCHMARK])
        deposit = rates.benchmark_rate(rows, code=rates.DEPOSIT_BENCHMARK)
        cpi = rates.benchmark_rate(rows, code=rates.INFLATION_BENCHMARK)
        if deposit is not None:
            risk_free = rates.RiskFree(
                rate=deposit[0], source=f"TEFAS {rates.DEPOSIT_BENCHMARK} (12m)", as_of=deposit[1]
            )
        if cpi is not None:
            inflation = cpi[0]

    risk_free_rate = risk_free.rate if risk_free else None
    real_risk_free = rates.real_rate(risk_free_rate, inflation)

    # The premium is built on the market's OWN yield rather than the median
    # company's: it is a statement about the asset class, and the asset class is
    # weighted by value.
    #
    # An earnings yield is a REAL yield — earnings grow with inflation, and
    # Turkish statements are inflation-adjusted at source since 2023 — so where
    # inflation is known the comparison is real against real. Subtracting a 40%
    # nominal deposit rate from a 7.6% earnings yield produced a premium of
    # MINUS 32% on the first run, which reads as a catastrophically overpriced
    # market and is nothing but the missing inflation term. Against the real
    # deposit rate of 6.5% the same market is roughly fairly priced.
    #
    # Where inflation is not known the nominal rate is used and the row says so.
    # At US inflation that distortion is second order; at Turkish inflation it is
    # the whole number.
    comparison_rate = real_risk_free if real_risk_free is not None else risk_free_rate
    premium = None if weighted is None or comparison_rate is None else weighted - comparison_rate

    assessed = regime.assess(
        index_close=index_close,
        index_ma=index_ma,
        breadth=breadth_value,
        equity_risk_premium=premium,
    )

    row: dict[str, Any] = {
        "market": market,
        "as_of": as_of,
        "index_symbol": symbol,
        "index_close": index_close,
        "index_ma_200": index_ma,
        "index_above_ma_pct": assessed.index_above_ma_pct,
        "index_return_12m": index_return_12m,
        "trend": assessed.trend,
        "breadth_above_200d": breadth_value,
        "breadth_measured": breadth_measured,
        "earnings_yield_weighted": weighted,
        "earnings_yield_median": median,
        "valuation_measured": int(valuation.get("measured") or 0),
        "risk_free_rate": risk_free_rate,
        # The source string names the rate AND the basis the premium was
        # measured on, because the two are different numbers here: the stored
        # rate is nominal and the comparison is real.
        "risk_free_source": (
            f"{risk_free.source}; premium vs "
            f"{'real rate after inflation' if real_risk_free is not None else 'this nominal rate'}"
            if risk_free
            else None
        ),
        "equity_risk_premium": premium,
        "inflation_rate": inflation,
        "real_risk_free_rate": real_risk_free,
        "risk_budget": assessed.risk_budget,
        "risk_budget_reason": assessed.reason,
    }
    await repository.upsert_regime(session, row, now=now)
    logger.info(
        "market_regime_built",
        market=market,
        trend=assessed.trend,
        breadth=breadth_value,
        premium=premium,
        risk_budget=assessed.risk_budget,
    )
    return row
