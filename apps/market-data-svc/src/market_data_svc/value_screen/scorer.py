"""Attaching what happened to what the screen said.

Walks every dated ranking forward by each horizon and writes an outcome row.
Re-runnable: a row that was not yet mature the last time is simply rewritten
once it is.

Three mechanics carry the honesty of the whole exercise.

**The exit is a SESSION offset from the entry, per symbol.** Counting calendar
days would land on a holiday for a large share of the universe and silently
shorten or lengthen the horizon per company, which is a bias correlated with
liquidity.

**A horizon that has not elapsed is written as unmatured with NULL returns.**
Not skipped and not zeroed. Skipping hides how much of the record is still
pending, and zeroing invents a result.

**The benchmark is walked over the SAME dates**, not over its own session list.
An index that trades on a day a company does not would otherwise contribute a
return the company had no chance to earn.

**The scorecard is cached against the newest ranking date.** Its eighteen
aggregate queries cost about seven seconds of database time, but the endpoint
was taking twenty to fifty: market-data-svc runs the derived-metrics rebuild and
the screen itself in the same process, and those hold the event loop for long
stretches. The inputs only change when a new ranking is published, so the answer
is computed once per publication and served from memory after that. The worker
warms it after each run, so the first reader rarely pays.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

from market_data_svc.value_screen import outcomes, repository
from platform_observability import get_logger

logger = get_logger(__name__)

#: Which index each market's excess return is measured against.
BENCHMARK = {"bist": "XU100", "us": "SPY"}

#: market -> (ranking date the report was computed for, the report).
#: Keyed by the date rather than by a clock TTL: the report is a pure function
#: of the outcomes, and those change exactly when a new ranking is published.
_CACHE: dict[str, tuple[date | None, list[outcomes.HorizonReport]]] = {}


def clear_cache() -> None:
    """Drop the memoised scorecards. For tests and for a forced recompute."""
    _CACHE.clear()


def _exit_at(series: Sequence[tuple[date, float]], *, entry: date, horizon: int) -> tuple[date, float] | None:
    """The session ``horizon`` steps after the first one on or after ``entry``.

    ``None`` when the series does not reach that far — which is what "not
    matured yet" looks like from the data's point of view.
    """
    start = next((index for index, (when, _) in enumerate(series) if when >= entry), None)
    if start is None:
        return None
    target = start + horizon
    if target >= len(series):
        return None
    return series[target]


def _entry_at(series: Sequence[tuple[date, float]], *, entry: date) -> tuple[date, float] | None:
    return next(((when, close) for when, close in series if when >= entry), None)


def build_outcome_rows(
    *,
    market: str,
    as_of: date,
    scored: list[dict[str, Any]],
    closes: dict[str, list[tuple[date, float]]],
    index: Sequence[tuple[date, float]],
    horizons: Sequence[int] = outcomes.HORIZONS,
) -> list[dict[str, Any]]:
    """One dated ranking, scored across every horizon."""
    if not scored:
        return []

    ranked = [row for row in scored if row.get("composite") is not None]
    deciles = outcomes.assign_deciles([float(row["composite"]) for row in ranked])
    decile_by_symbol = {row["symbol"]: bucket for row, bucket in zip(ranked, deciles, strict=True)} if deciles else {}

    rows: list[dict[str, Any]] = []
    for horizon in horizons:
        # The benchmark's own entry and exit, taken once per horizon.
        index_entry = _entry_at(index, entry=as_of)
        index_exit = _exit_at(index, entry=as_of, horizon=horizon)
        benchmark_return = (
            outcomes.forward_return(index_entry[1], index_exit[1]) if index_entry and index_exit else None
        )

        for row in ranked:
            symbol = row["symbol"]
            series = closes.get(symbol)
            if not series:
                continue
            entry = _entry_at(series, entry=as_of)
            if entry is None:
                continue
            exit_point = _exit_at(series, entry=as_of, horizon=horizon)
            company_return = outcomes.forward_return(entry[1], exit_point[1]) if exit_point is not None else None
            excess = outcomes.excess_return(company_return, benchmark_return)
            matured = exit_point is not None and benchmark_return is not None

            rows.append(
                {
                    "market": market,
                    "as_of": as_of,
                    "symbol": symbol,
                    "horizon_sessions": horizon,
                    "verdict": row["verdict"],
                    "composite": row["composite"],
                    "value_z": row.get("value_z"),
                    "quality_z": row.get("quality_z"),
                    "safety_z": row.get("safety_z"),
                    "momentum_z": row.get("momentum_z"),
                    "sector": row.get("sector"),
                    "decile": decile_by_symbol.get(symbol),
                    "entry_date": entry[0],
                    "entry_price": entry[1],
                    "exit_date": exit_point[0] if exit_point else None,
                    "exit_price": exit_point[1] if exit_point else None,
                    "return_pct": company_return if matured else None,
                    "benchmark_symbol": BENCHMARK.get(market),
                    "benchmark_return_pct": benchmark_return if matured else None,
                    "excess_return_pct": excess if matured else None,
                    "matured": matured,
                }
            )
    return rows


async def score_market(session: Any, *, market: str, now: datetime) -> dict[str, int]:
    """Score every dated ranking this market has published."""
    dates = await repository.screen_dates(session, market=market)
    if not dates:
        return {"runs": 0, "rows": 0, "matured": 0}

    since = min(dates)
    closes = await repository.session_closes(session, market=market, since=since)
    index = await repository.index_series(session, market=market, symbol=BENCHMARK[market], since=since)

    written = 0
    matured = 0
    for as_of in dates:
        scored = await repository.scored_on(session, market=market, as_of=as_of)
        rows = build_outcome_rows(market=market, as_of=as_of, scored=scored, closes=closes, index=index)
        written += await repository.upsert_outcomes(session, rows, now=now)
        matured += sum(1 for row in rows if row["matured"])

    logger.info("value_outcomes_scored", market=market, runs=len(dates), rows=written, matured=matured)
    return {"runs": len(dates), "rows": written, "matured": matured}


async def report(session: Any, *, market: str, use_cache: bool = True) -> list[outcomes.HorizonReport]:
    """The H1/H2/H3 read, from matured outcomes only.

    Every aggregate is computed in Postgres. The previous version read the whole
    outcome table into Python and took 53 seconds per market; this issues six
    small aggregate queries per horizon instead, and memoises the answer against
    the newest ranking date — see the module docstring for why the queries being
    fast was not enough.
    """
    latest = await repository.latest_as_of(session, market=market)
    if use_cache:
        cached = _CACHE.get(market)
        if cached is not None and cached[0] == latest:
            return cached[1]
    # Monthly rankings over a 12-month horizon overlap almost entirely, so the
    # row count overstates the evidence by an order of magnitude. The run dates
    # are what bound it.
    dates = await repository.screen_dates(session, market=market)
    step_sessions = 21

    reports: list[outcomes.HorizonReport] = []
    for horizon in outcomes.HORIZONS:
        scored, composite_ic = await repository.rank_ic(session, market=market, horizon=horizon, column="composite")
        if scored == 0:
            reports.append(
                outcomes.assemble(
                    horizon_sessions=horizon,
                    scored=0,
                    composite_ic=None,
                    block_ic={},
                    deciles=(),
                )
            )
            continue

        block_ic: dict[str, float | None] = {}
        for block in ("value", "quality", "safety", "momentum"):
            _n, ic = await repository.rank_ic(session, market=market, horizon=horizon, column=f"{block}_z")
            block_ic[block] = ic

        deciles = tuple(
            outcomes.DecileStat(
                decile=int(row["decile"]),
                count=int(row["n"]),
                mean_excess=float(row["mean_excess"]),
                median_excess=float(row["median_excess"]),
                hit_rate=float(row["hit_rate"]),
            )
            for row in await repository.decile_stats(session, market=market, horizon=horizon)
        )

        reports.append(
            outcomes.assemble(
                horizon_sessions=horizon,
                scored=scored,
                composite_ic=composite_ic,
                block_ic=block_ic,
                deciles=deciles,
                periods=outcomes.independent_periods(
                    run_dates=dates, horizon_sessions=horizon, step_sessions=step_sessions
                ),
            )
        )
    _CACHE[market] = (latest, reports)
    return reports
