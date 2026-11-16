"""Reads and writes for the value screen.

The momentum query is the interesting one. Pulling every session for 3,800
symbols to compute three numbers each would move millions of rows into Python
for nothing, so the window arithmetic happens in Postgres and one row per symbol
comes back.

Session offsets are used rather than calendar dates because that is what the
factors mean: "a month ago" is 21 trading sessions, not 30 days, and a calendar
lookup lands on a weekend or a holiday for a large fraction of the universe.

Every price read takes an ``as_of`` and clips the series at it. That is what
makes the screen runnable at a past date — without it a historical run would
compute today's momentum against a past fundamental, which is the most
flattering possible error.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor

#: Trading sessions in the momentum windows. 21 is a month, 252 a year.
SESSIONS_1M = 21
SESSIONS_12M = 252
SESSIONS_200D = 200

_US_PRICES = text(
    """
    WITH recent AS (
        SELECT b.symbol, b.trade_date, b.close,
               row_number() OVER (PARTITION BY b.symbol ORDER BY b.trade_date DESC) AS rn
        FROM market_data.equity_daily_adjusted b
        JOIN market_data.equity_series_integrity i
          ON i.market = 'us' AND i.symbol = b.symbol
        WHERE b.adjustment = 'all'
          -- Only the segment that belongs to the company trading under this
          -- ticker today. A reassigned ticker otherwise shows a decade-long
          -- "recovery" that happened to a different company.
          AND b.trade_date >= i.usable_from
          AND b.trade_date <= CAST(:as_of AS date)
    )
    SELECT symbol,
           max(close) FILTER (WHERE rn = 1) AS last_close,
           max(trade_date) FILTER (WHERE rn = 1) AS last_session,
           max(close) FILTER (WHERE rn = :sessions_1m) AS close_1m,
           max(close) FILTER (WHERE rn = :sessions_12m) AS close_12m,
           avg(close) FILTER (WHERE rn <= :sessions_200d) AS ma_200,
           max(close) FILTER (WHERE rn <= :sessions_12m) AS high_52w,
           count(*) AS sessions
    FROM recent
    WHERE rn <= :sessions_12m
    GROUP BY symbol
    """
)

_BIST_PRICES = text(
    """
    WITH recent AS (
        SELECT ticker AS symbol, tarih AS trade_date, kapanis AS close,
               row_number() OVER (PARTITION BY ticker ORDER BY tarih DESC) AS rn
        FROM market_data.bist_daily
        WHERE kapanis IS NOT NULL AND kapanis > 0
          AND tarih <= CAST(:as_of AS date)
    )
    SELECT symbol,
           max(close) FILTER (WHERE rn = 1) AS last_close,
           max(trade_date) FILTER (WHERE rn = 1) AS last_session,
           max(close) FILTER (WHERE rn = :sessions_1m) AS close_1m,
           max(close) FILTER (WHERE rn = :sessions_12m) AS close_12m,
           avg(close) FILTER (WHERE rn <= :sessions_200d) AS ma_200,
           max(close) FILTER (WHERE rn <= :sessions_12m) AS high_52w,
           count(*) AS sessions
    FROM recent
    WHERE rn <= :sessions_12m
    GROUP BY symbol
    """
)

#: Size, sector and tradability for the US universe. ``day_volume * last_sale``
#: is the dollar turnover the liquidity gate reads.
_US_PROFILE = text(
    """
    SELECT symbol, name, sector, market_cap, last_sale, day_volume,
           (day_volume * last_sale) AS dollar_volume
    FROM market_data.equity_universe
    WHERE NOT is_etf
    """
)

#: BIST size and sector. ``hacim`` is deliberately not read: it is zero in every
#: stored row, so the free float's value stands in for tradability.
_BIST_PROFILE = text(
    """
    SELECT i.ticker AS symbol, i.unvan AS name, i.sektor AS sector,
           i.piyasa_degeri AS market_cap, i.fiili_dolasim AS free_float_shares
    FROM market_data.bist_instruments i
    WHERE i.islem_goruyor AND i.sektor IS NOT NULL
    """
)

#: The newest fundamentals row per company that was already public. ``as_of``
#: filters on availability, not on the period, so a rebuild for a past date sees
#: what a reader could have seen.
_LATEST_FUNDAMENTALS = text(
    """
    SELECT DISTINCT ON (symbol) *
    FROM market_data.equity_fundamentals_ltm
    WHERE market = :market
      AND available_from <= CAST(:as_of AS date)
    ORDER BY symbol, period_end DESC
    """
)

_UPSERT_SCORES = text(
    """
    INSERT INTO market_data.equity_value_scores (
        market, as_of, symbol, name, sector, cohort, cohort_size,
        period_end, available_from, currency, price, market_cap, enterprise_value,
        earnings_yield, ebitda_to_ev, book_to_price, sales_to_ev, fcf_yield,
        gross_profit_to_assets, roe, roa, accruals_inverted,
        net_debt_to_ebitda_inverted, interest_cover, current_ratio, f_score, fx_position_to_equity,
        momentum_12_1, above_200d, high_52w_proximity,
        value_z, quality_z, safety_z, momentum_z, composite, rank_in_cohort, rank_in_market,
        peer_discount_pct, implied_upside_pct, decile,
        passed_gates, gate_failures, verdict, computed_at
    ) VALUES (
        :market, :as_of, :symbol, :name, :sector, :cohort, :cohort_size,
        :period_end, :available_from, :currency, :price, :market_cap, :enterprise_value,
        :earnings_yield, :ebitda_to_ev, :book_to_price, :sales_to_ev, :fcf_yield,
        :gross_profit_to_assets, :roe, :roa, :accruals_inverted,
        :net_debt_to_ebitda_inverted, :interest_cover, :current_ratio, :f_score, :fx_position_to_equity,
        :momentum_12_1, :above_200d, :high_52w_proximity,
        :value_z, :quality_z, :safety_z, :momentum_z, :composite, :rank_in_cohort, :rank_in_market,
        :peer_discount_pct, :implied_upside_pct, :decile,
        :passed_gates, :gate_failures, :verdict, :now
    )
    ON CONFLICT (market, as_of, symbol) DO UPDATE SET
        name = EXCLUDED.name, sector = EXCLUDED.sector,
        cohort = EXCLUDED.cohort, cohort_size = EXCLUDED.cohort_size,
        period_end = EXCLUDED.period_end, available_from = EXCLUDED.available_from,
        currency = EXCLUDED.currency, price = EXCLUDED.price,
        market_cap = EXCLUDED.market_cap, enterprise_value = EXCLUDED.enterprise_value,
        earnings_yield = EXCLUDED.earnings_yield, ebitda_to_ev = EXCLUDED.ebitda_to_ev,
        book_to_price = EXCLUDED.book_to_price, sales_to_ev = EXCLUDED.sales_to_ev,
        fcf_yield = EXCLUDED.fcf_yield,
        gross_profit_to_assets = EXCLUDED.gross_profit_to_assets,
        roe = EXCLUDED.roe, roa = EXCLUDED.roa, accruals_inverted = EXCLUDED.accruals_inverted,
        net_debt_to_ebitda_inverted = EXCLUDED.net_debt_to_ebitda_inverted,
        interest_cover = EXCLUDED.interest_cover, current_ratio = EXCLUDED.current_ratio,
        f_score = EXCLUDED.f_score, fx_position_to_equity = EXCLUDED.fx_position_to_equity,
        momentum_12_1 = EXCLUDED.momentum_12_1, above_200d = EXCLUDED.above_200d,
        high_52w_proximity = EXCLUDED.high_52w_proximity,
        value_z = EXCLUDED.value_z, quality_z = EXCLUDED.quality_z,
        safety_z = EXCLUDED.safety_z, momentum_z = EXCLUDED.momentum_z,
        composite = EXCLUDED.composite, rank_in_cohort = EXCLUDED.rank_in_cohort,
        rank_in_market = EXCLUDED.rank_in_market,
        peer_discount_pct = EXCLUDED.peer_discount_pct,
        implied_upside_pct = EXCLUDED.implied_upside_pct,
        decile = EXCLUDED.decile,
        passed_gates = EXCLUDED.passed_gates, gate_failures = EXCLUDED.gate_failures,
        verdict = EXCLUDED.verdict, computed_at = EXCLUDED.computed_at
    """
)

_LATEST_AS_OF = text("SELECT max(as_of) FROM market_data.equity_value_scores WHERE market = :market")

_SCREEN = text(
    """
    SELECT *
    FROM market_data.equity_value_scores
    WHERE market = :market
      AND as_of = :as_of
      AND (NOT CAST(:only_passing AS boolean) OR passed_gates)
      AND (CAST(:sector AS text) IS NULL OR sector = CAST(:sector AS text))
      AND (CAST(:verdict AS text) IS NULL OR verdict = CAST(:verdict AS text))
    ORDER BY composite DESC NULLS LAST
    LIMIT :limit
    """
)

#: One company's newest scored row, whatever date the screen last ran.
_ONE_COMPANY = text(
    """
    SELECT * FROM market_data.equity_value_scores
    WHERE market = :market AND symbol = :symbol
    ORDER BY as_of DESC
    LIMIT 1
    """
)

#: The company's cohort on that date, for the peer comparison. Everything the
#: page needs to say "this is what ordinary looks like here".
_COHORT_ROWS = text(
    """
    SELECT symbol, name, composite, earnings_yield, book_to_price, fcf_yield,
           ebitda_to_ev, sales_to_ev, roe, f_score, peer_discount_pct, implied_upside_pct
    FROM market_data.equity_value_scores
    WHERE market = :market AND as_of = :as_of AND cohort = :cohort AND passed_gates
    ORDER BY composite DESC NULLS LAST
    """
)

_SYMBOL_HISTORY = text(
    """
    SELECT * FROM market_data.equity_value_scores
    WHERE market = :market AND symbol = :symbol
    ORDER BY as_of DESC
    LIMIT :limit
    """
)

_SUMMARY = text(
    """
    SELECT market, as_of,
           count(*) AS scored,
           count(*) FILTER (WHERE passed_gates) AS passing,
           count(*) FILTER (WHERE verdict = 'undervalued') AS undervalued,
           count(DISTINCT sector) AS sectors
    FROM market_data.equity_value_scores
    WHERE as_of = (SELECT max(as_of) FROM market_data.equity_value_scores s WHERE s.market = equity_value_scores.market)
    GROUP BY market, as_of
    ORDER BY market
    """
)


def _price_params(as_of: date) -> dict[str, Any]:
    return {
        "sessions_1m": SESSIONS_1M,
        "sessions_12m": SESSIONS_12M,
        "sessions_200d": SESSIONS_200D,
        "as_of": as_of,
    }


async def us_prices(executor: AsyncExecutor, *, as_of: date) -> dict[str, dict[str, Any]]:
    result = await executor.execute(_US_PRICES, _price_params(as_of))
    return {row[0]: dict(row._mapping) for row in result.fetchall()}


async def bist_prices(executor: AsyncExecutor, *, as_of: date) -> dict[str, dict[str, Any]]:
    result = await executor.execute(_BIST_PRICES, _price_params(as_of))
    return {row[0]: dict(row._mapping) for row in result.fetchall()}


async def us_profiles(executor: AsyncExecutor) -> dict[str, dict[str, Any]]:
    result = await executor.execute(_US_PROFILE)
    return {row[0]: dict(row._mapping) for row in result.fetchall()}


async def bist_profiles(executor: AsyncExecutor) -> dict[str, dict[str, Any]]:
    result = await executor.execute(_BIST_PROFILE)
    return {row[0]: dict(row._mapping) for row in result.fetchall()}


async def latest_fundamentals(executor: AsyncExecutor, *, market: str, as_of: date) -> dict[str, dict[str, Any]]:
    result = await executor.execute(_LATEST_FUNDAMENTALS, {"market": market, "as_of": as_of})
    return {row._mapping["symbol"]: dict(row._mapping) for row in result.fetchall()}


async def upsert_scores(executor: AsyncExecutor, rows: list[dict[str, Any]], *, now: datetime) -> int:
    if not rows:
        return 0
    await executor.execute(_UPSERT_SCORES, [{**row, "now": now} for row in rows])
    return len(rows)


async def latest_as_of(executor: AsyncExecutor, *, market: str) -> date | None:
    value = (await executor.execute(_LATEST_AS_OF, {"market": market})).scalar()
    return value if isinstance(value, date) else None


async def screen(
    executor: AsyncExecutor,
    *,
    market: str,
    as_of: date,
    only_passing: bool = True,
    sector: str | None = None,
    verdict: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    result = await executor.execute(
        _SCREEN,
        {
            "market": market,
            "as_of": as_of,
            "only_passing": only_passing,
            "sector": sector,
            "verdict": verdict,
            "limit": limit,
        },
    )
    return [dict(row._mapping) for row in result.fetchall()]


async def one_company(executor: AsyncExecutor, *, market: str, symbol: str) -> dict[str, Any] | None:
    row = (await executor.execute(_ONE_COMPANY, {"market": market, "symbol": symbol})).fetchone()
    return None if row is None else dict(row._mapping)


async def cohort_rows(executor: AsyncExecutor, *, market: str, as_of: date, cohort: str) -> list[dict[str, Any]]:
    result = await executor.execute(_COHORT_ROWS, {"market": market, "as_of": as_of, "cohort": cohort})
    return [dict(row._mapping) for row in result.fetchall()]


async def symbol_history(executor: AsyncExecutor, *, market: str, symbol: str, limit: int = 60) -> list[dict[str, Any]]:
    result = await executor.execute(_SYMBOL_HISTORY, {"market": market, "symbol": symbol, "limit": limit})
    return [dict(row._mapping) for row in result.fetchall()]


async def summary(executor: AsyncExecutor) -> list[dict[str, Any]]:
    result = await executor.execute(_SUMMARY)
    return [dict(row._mapping) for row in result.fetchall()]


#: Market capitalisation at a past date, derived rather than stored.
#:
#: Neither market keeps a historical capitalisation: the Nasdaq screener figure
#: is current-only, and ``bist_daily.piyasa_degeri`` is NULL for every session
#: (0068 moved it to the instrument for exactly that reason). So a past cap is
#: reconstructed as the point-in-time share count times the price on the day.
#:
#: The share count comes from the fundamentals row that was PUBLIC at the time,
#: and the price from the split-adjusted series. That pairing is only correct
#: while no split has happened since — a split multiplies the modern share count
#: and divides the adjusted price, and the two do not cancel across time. The
#: caller therefore validates each symbol against its known current cap and
#: drops the ones that disagree; see ``backtest.usable_symbols``.
_HISTORICAL_CAP = text(
    """
    WITH priced AS (
        SELECT DISTINCT ON (symbol) symbol, trade_date, close
        FROM market_data.equity_daily_adjusted
        WHERE adjustment = 'split' AND trade_date <= CAST(:as_of AS date)
        ORDER BY symbol, trade_date DESC
    ),
    shares AS (
        SELECT DISTINCT ON (symbol) symbol, shares_outstanding
        FROM market_data.equity_fundamentals_ltm
        WHERE market = 'us'
          AND available_from <= CAST(:as_of AS date)
          AND shares_outstanding IS NOT NULL
          AND shares_outstanding > 0
        ORDER BY symbol, period_end DESC
    )
    SELECT p.symbol, p.close AS price, s.shares_outstanding AS shares,
           (p.close * s.shares_outstanding) AS market_cap
    FROM priced p
    JOIN shares s ON s.symbol = p.symbol
    """
)

#: Every date the screen has already published a ranking for.
_SCREEN_DATES = text("SELECT DISTINCT as_of FROM market_data.equity_value_scores WHERE market = :market ORDER BY as_of")

#: One dated ranking, with only the fields an outcome row needs.
_SCORED_ON = text(
    """
    SELECT symbol, verdict, composite, value_z, quality_z, safety_z, momentum_z, sector, price
    FROM market_data.equity_value_scores
    WHERE market = :market AND as_of = :as_of AND passed_gates AND composite IS NOT NULL
    """
)

#: Closing prices for one market, oldest first, for the forward walk.
_SESSION_CLOSES_US = text(
    """
    SELECT b.symbol, b.trade_date, b.close
    FROM market_data.equity_daily_adjusted b
    JOIN market_data.equity_series_integrity i ON i.market = 'us' AND i.symbol = b.symbol
    WHERE b.adjustment = 'all' AND b.trade_date >= i.usable_from AND b.trade_date >= CAST(:since AS date)
    ORDER BY b.symbol, b.trade_date
    """
)

_SESSION_CLOSES_BIST = text(
    """
    SELECT ticker AS symbol, tarih AS trade_date, kapanis AS close
    FROM market_data.bist_daily
    WHERE kapanis IS NOT NULL AND kapanis > 0 AND tarih >= CAST(:since AS date)
    ORDER BY ticker, tarih
    """
)

_INDEX_SERIES = text(
    """
    SELECT trade_date, close
    FROM market_data.market_index_daily
    WHERE market = :market AND symbol = :symbol AND trade_date >= CAST(:since AS date)
    ORDER BY trade_date
    """
)

_UPSERT_OUTCOME = text(
    """
    INSERT INTO market_data.value_screen_outcomes (
        market, as_of, symbol, horizon_sessions, verdict, composite,
        value_z, quality_z, safety_z, momentum_z, sector, decile,
        entry_date, entry_price, exit_date, exit_price, return_pct,
        benchmark_symbol, benchmark_return_pct, excess_return_pct, matured, scored_at
    ) VALUES (
        :market, :as_of, :symbol, :horizon_sessions, :verdict, :composite,
        :value_z, :quality_z, :safety_z, :momentum_z, :sector, :decile,
        :entry_date, :entry_price, :exit_date, :exit_price, :return_pct,
        :benchmark_symbol, :benchmark_return_pct, :excess_return_pct, :matured, :now
    )
    ON CONFLICT (market, as_of, symbol, horizon_sessions) DO UPDATE SET
        verdict = EXCLUDED.verdict, composite = EXCLUDED.composite,
        value_z = EXCLUDED.value_z, quality_z = EXCLUDED.quality_z,
        safety_z = EXCLUDED.safety_z, momentum_z = EXCLUDED.momentum_z,
        sector = EXCLUDED.sector, decile = EXCLUDED.decile,
        exit_date = EXCLUDED.exit_date, exit_price = EXCLUDED.exit_price,
        return_pct = EXCLUDED.return_pct,
        benchmark_symbol = EXCLUDED.benchmark_symbol,
        benchmark_return_pct = EXCLUDED.benchmark_return_pct,
        excess_return_pct = EXCLUDED.excess_return_pct,
        matured = EXCLUDED.matured, scored_at = EXCLUDED.scored_at
    """
)

#: Rank correlation between one score column and the forward excess return,
#: computed in the database.
#:
#: This used to pull every matured outcome into Python — 174,000 rows per
#: horizon, 53 seconds per market, growing with the record and heading for the
#: gateway's 60-second ceiling. Postgres does the same arithmetic over an index.
#:
#: Two details make it Spearman rather than something that resembles it.
#: ``rank()`` alone is the MINIMUM rank, which biases every tie downward, so the
#: average rank is reconstructed as ``rank + (peers - 1) / 2``. And ``corr()``
#: over those ranks is the definition of Spearman, not an approximation of it.
#:
#: The score column is interpolated rather than bound because a bind parameter
#: cannot name a column. Every caller passes a member of ``SCORE_COLUMNS``,
#: which is a module constant and never reaches this from a request.
_RANK_IC = """
    WITH base AS (
        SELECT {column} AS score, excess_return_pct AS outcome
        FROM market_data.value_screen_outcomes
        WHERE market = :market AND horizon_sessions = :horizon AND matured
          AND excess_return_pct IS NOT NULL AND {column} IS NOT NULL
    ),
    ranked AS (
        SELECT
            rank() OVER (ORDER BY score) + (count(*) OVER (PARTITION BY score) - 1) / 2.0 AS rx,
            rank() OVER (ORDER BY outcome) + (count(*) OVER (PARTITION BY outcome) - 1) / 2.0 AS ry
        FROM base
    )
    SELECT count(*) AS n, corr(rx, ry) AS ic FROM ranked
"""

#: Columns the IC may be computed over. A whitelist, because the column name is
#: interpolated into the statement above.
SCORE_COLUMNS: tuple[str, ...] = ("composite", "value_z", "quality_z", "safety_z", "momentum_z")

#: Forward performance per decile, aggregated in the database for the same
#: reason. The hit rate is a share of positive excess returns, not of positive
#: returns: beating the index is the claim being scored.
_DECILE_STATS = text(
    """
    SELECT decile,
           count(*) AS n,
           avg(excess_return_pct) AS mean_excess,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY excess_return_pct) AS median_excess,
           count(*) FILTER (WHERE excess_return_pct > 0)::float8 / count(*) AS hit_rate
    FROM market_data.value_screen_outcomes
    WHERE market = :market AND horizon_sessions = :horizon AND matured
      AND excess_return_pct IS NOT NULL AND decile IS NOT NULL
    GROUP BY decile
    ORDER BY decile
    """
)

#: What companies in each decile actually went on to do. The counterweight to
#: ``implied_upside_pct``: that column says what re-rating would be worth, this
#: one says what standing in that decile has historically been worth. Only the
#: second is evidence about the future.
_DECILE_BASE_RATES = text(
    """
    SELECT decile,
           count(*) AS n,
           avg(excess_return_pct) AS mean_excess,
           count(*) FILTER (WHERE excess_return_pct > 0)::float8 / count(*) AS hit_rate
    FROM market_data.value_screen_outcomes
    WHERE market = :market AND horizon_sessions = :horizon AND matured
      AND excess_return_pct IS NOT NULL AND decile IS NOT NULL
    GROUP BY decile
    ORDER BY decile
    """
)

_OUTCOME_SUMMARY = text(
    """
    SELECT market, horizon_sessions,
           count(*) AS logged,
           count(*) FILTER (WHERE matured) AS matured,
           count(*) FILTER (WHERE verdict = 'undervalued') AS undervalued,
           min(as_of) AS first_run,
           max(as_of) AS last_run
    FROM market_data.value_screen_outcomes
    GROUP BY market, horizon_sessions
    ORDER BY market, horizon_sessions
    """
)


async def historical_caps(executor: AsyncExecutor, *, as_of: date) -> dict[str, dict[str, Any]]:
    result = await executor.execute(_HISTORICAL_CAP, {"as_of": as_of})
    return {row[0]: dict(row._mapping) for row in result.fetchall()}


async def screen_dates(executor: AsyncExecutor, *, market: str) -> list[date]:
    result = await executor.execute(_SCREEN_DATES, {"market": market})
    return [row[0] for row in result.fetchall()]


async def scored_on(executor: AsyncExecutor, *, market: str, as_of: date) -> list[dict[str, Any]]:
    result = await executor.execute(_SCORED_ON, {"market": market, "as_of": as_of})
    return [dict(row._mapping) for row in result.fetchall()]


async def session_closes(executor: AsyncExecutor, *, market: str, since: date) -> dict[str, list[tuple[date, float]]]:
    statement = _SESSION_CLOSES_BIST if market == "bist" else _SESSION_CLOSES_US
    result = await executor.execute(statement, {"since": since})
    out: dict[str, list[tuple[date, float]]] = {}
    for symbol, trade_date, close in result.fetchall():
        out.setdefault(symbol, []).append((trade_date, float(close)))
    return out


async def index_series(executor: AsyncExecutor, *, market: str, symbol: str, since: date) -> list[tuple[date, float]]:
    result = await executor.execute(_INDEX_SERIES, {"market": market, "symbol": symbol, "since": since})
    return [(row[0], float(row[1])) for row in result.fetchall()]


async def upsert_outcomes(executor: AsyncExecutor, rows: list[dict[str, Any]], *, now: datetime) -> int:
    if not rows:
        return 0
    await executor.execute(_UPSERT_OUTCOME, [{**row, "now": now} for row in rows])
    return len(rows)


async def rank_ic(executor: AsyncExecutor, *, market: str, horizon: int, column: str) -> tuple[int, float | None]:
    """Spearman correlation of one score against forward excess return."""
    if column not in SCORE_COLUMNS:
        raise ValueError(f"{column!r} is not a scoreable column")
    statement = text(_RANK_IC.format(column=column))
    row = (await executor.execute(statement, {"market": market, "horizon": horizon})).fetchone()
    if row is None:
        return 0, None
    return int(row[0] or 0), None if row[1] is None else float(row[1])


async def decile_stats(executor: AsyncExecutor, *, market: str, horizon: int) -> list[dict[str, Any]]:
    result = await executor.execute(_DECILE_STATS, {"market": market, "horizon": horizon})
    return [dict(row._mapping) for row in result.fetchall()]


async def decile_base_rates(executor: AsyncExecutor, *, market: str, horizon: int) -> list[dict[str, Any]]:
    result = await executor.execute(_DECILE_BASE_RATES, {"market": market, "horizon": horizon})
    return [dict(row._mapping) for row in result.fetchall()]


async def outcome_summary(executor: AsyncExecutor) -> list[dict[str, Any]]:
    result = await executor.execute(_OUTCOME_SUMMARY)
    return [dict(row._mapping) for row in result.fetchall()]
