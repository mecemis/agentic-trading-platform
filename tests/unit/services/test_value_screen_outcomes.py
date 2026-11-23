"""V6 — measuring whether the screen was right.

This is the layer that makes the ranking falsifiable, so the tests are about the
ways a scoring harness flatters itself.

**Absolute returns flatter.** A 12% gain in a market that rose 20% is a failure.

**Zero-filling an unmatured horizon flatters.** It understates early and then
improves mysteriously as horizons elapse, which looks exactly like a model
getting better.

**A row count flatters.** Monthly rankings over a twelve-month horizon overlap
eleven-twelfths of the time; thirty thousand outcomes are two or three pieces of
evidence, and reporting only the row count makes the weakest result on the page
look like the best-supported one.

**Joining scores instead of copying them flatters.** The screen is idempotent
per date, so re-running it after a methodology change rewrites that day's
ranking — and a join would credit today's model with yesterday's results.
"""

from __future__ import annotations

from datetime import date

import pytest
from market_data_svc.value_screen import outcomes, repository
from market_data_svc.value_screen.scorer import BENCHMARK, build_outcome_rows

pytestmark = pytest.mark.unit


# --- Returns -----------------------------------------------------------------


def test_excess_return_is_measured_against_the_index() -> None:
    """A 12% gain while the index rose 20% is a failure, not a success."""
    assert outcomes.excess_return(0.12, 0.20) == pytest.approx(-0.08)


def test_a_non_positive_entry_is_not_a_price() -> None:
    assert outcomes.forward_return(0.0, 10.0) is None
    assert outcomes.forward_return(-1.0, 10.0) is None


def test_a_missing_leg_yields_no_excess() -> None:
    assert outcomes.excess_return(0.12, None) is None
    assert outcomes.excess_return(None, 0.20) is None


# --- Deciles -----------------------------------------------------------------


def test_a_cohort_too_small_gets_no_deciles() -> None:
    """A decile of five is a sample, not a bucket, and the spread between two of
    them is noise with a confident label."""
    assert outcomes.assign_deciles([1.0] * 20) is None


def test_deciles_run_best_first() -> None:
    scores = [float(n) for n in range(100)]

    buckets = outcomes.assign_deciles(scores)

    assert buckets is not None
    # The highest composite is decile 1.
    assert buckets[99] == 1
    assert buckets[0] == outcomes.DECILES


# --- The correlation, now in SQL --------------------------------------------


def test_only_whitelisted_columns_can_be_correlated() -> None:
    """The column name is interpolated into the statement, so the whitelist is
    the thing standing between it and an injection. It is a module constant and
    never reaches the query from a request, but the guard is cheap and the
    consequence of losing it is not."""
    assert set(repository.SCORE_COLUMNS) == {
        "composite",
        "value_z",
        "quality_z",
        "safety_z",
        "momentum_z",
    }


def test_the_rank_correlation_uses_average_ranks() -> None:
    """``rank()`` alone is the MINIMUM rank, which biases every tie downward.
    Spearman is Pearson over AVERAGE ranks, so the SQL reconstructs them."""
    sql = repository._RANK_IC

    assert "rank() OVER (ORDER BY score)" in sql
    assert "count(*) OVER (PARTITION BY score) - 1) / 2.0" in sql
    assert "corr(rx, ry)" in sql


def test_the_hit_rate_counts_beating_the_index_not_going_up() -> None:
    """A 12% gain in a market that rose 20% is a failure, and a hit rate over
    raw returns would record it as a success."""
    assert "excess_return_pct > 0" in str(repository._DECILE_STATS)


# --- The sample-size honesty rule --------------------------------------------


def test_overlapping_runs_are_not_independent_evidence() -> None:
    """31 monthly rankings scored over 12 months span about two and a half
    independent years, not 31."""
    periods = outcomes.independent_periods(run_dates=[object()] * 31, horizon_sessions=252, step_sessions=21)

    assert periods is not None
    assert 2.0 < periods < 3.0


def test_a_short_horizon_yields_more_independent_periods() -> None:
    short = outcomes.independent_periods(run_dates=[object()] * 31, horizon_sessions=63, step_sessions=21)
    long = outcomes.independent_periods(run_dates=[object()] * 31, horizon_sessions=252, step_sessions=21)

    assert short is not None and long is not None
    assert short > long


def test_no_runs_means_no_periods() -> None:
    assert outcomes.independent_periods(run_dates=[], horizon_sessions=252, step_sessions=21) is None


# --- The long/short cost --------------------------------------------------------


def _decile(decile: int, mean: float) -> outcomes.DecileStat:
    return outcomes.DecileStat(decile=decile, count=100, mean_excess=mean, median_excess=mean, hit_rate=0.5)


def test_the_spread_pays_the_cost_on_both_legs() -> None:
    """A long/short position pays a round trip on each leg. What a round trip
    costs is a modelling assumption, which is why this step stayed in Python
    rather than moving into SQL with the rest."""
    report = outcomes.assemble(
        horizon_sessions=252,
        scored=1000,
        composite_ic=0.05,
        block_ic={},
        deciles=[_decile(1, 0.06), _decile(10, -0.02)],
        round_trip_cost=0.005,
    )

    assert report.decile_spread == pytest.approx(0.08)
    assert report.spread_after_costs == pytest.approx(0.07)
    assert report.top_decile_excess == pytest.approx(0.06)


def test_a_missing_decile_leaves_no_spread() -> None:
    """A spread needs both ends. Reporting the top decile alone as a "spread"
    would credit the screen with a short leg it never measured."""
    report = outcomes.assemble(
        horizon_sessions=252,
        scored=1000,
        composite_ic=0.05,
        block_ic={},
        deciles=[_decile(1, 0.06)],
    )

    assert report.decile_spread is None
    assert report.spread_after_costs is None
    assert report.top_decile_excess == pytest.approx(0.06)


# --- Walking a ranking forward -----------------------------------------------


def _series(start: date, prices: list[float]) -> list[tuple[date, float]]:
    from datetime import timedelta

    return [(start + timedelta(days=n), price) for n, price in enumerate(prices)]


def test_an_unmatured_horizon_is_logged_with_null_returns() -> None:
    """Not skipped — skipping hides how much of the record is pending — and not
    zeroed, which would invent a result."""
    as_of = date(2026, 9, 1)
    rows = build_outcome_rows(
        market="us",
        as_of=as_of,
        scored=[
            {
                "symbol": "AAA",
                "verdict": "undervalued",
                "composite": 1.0,
                "value_z": 1.0,
                "quality_z": None,
                "safety_z": None,
                "momentum_z": None,
                "sector": "tech",
            }
        ],
        closes={"AAA": _series(as_of, [100.0, 101.0, 102.0])},
        index=_series(as_of, [50.0, 50.5, 51.0]),
        horizons=(63,),
    )

    assert len(rows) == 1
    assert rows[0]["matured"] is False
    assert rows[0]["return_pct"] is None
    assert rows[0]["excess_return_pct"] is None
    # The entry is still recorded: the call WAS made on that day.
    assert rows[0]["entry_price"] == 100.0


def test_a_matured_horizon_carries_the_excess_return() -> None:
    as_of = date(2026, 1, 1)
    company = _series(as_of, [100.0] + [100.0 + n for n in range(1, 12)])
    index = _series(as_of, [100.0] + [100.0 + n * 0.5 for n in range(1, 12)])

    rows = build_outcome_rows(
        market="us",
        as_of=as_of,
        scored=[
            {
                "symbol": "AAA",
                "verdict": "undervalued",
                "composite": 1.0,
                "value_z": 1.0,
                "quality_z": None,
                "safety_z": None,
                "momentum_z": None,
                "sector": "tech",
            }
        ],
        closes={"AAA": company},
        index=index,
        horizons=(10,),
    )

    row = rows[0]
    assert row["matured"] is True
    assert row["return_pct"] == pytest.approx(0.10)
    assert row["benchmark_return_pct"] == pytest.approx(0.05)
    assert row["excess_return_pct"] == pytest.approx(0.05)


def test_the_scores_are_copied_onto_the_outcome_row() -> None:
    """The screen is idempotent per date, so re-running it after a methodology
    change rewrites that day's ranking. A join would credit today's model with
    yesterday's results."""
    as_of = date(2026, 1, 1)
    rows = build_outcome_rows(
        market="us",
        as_of=as_of,
        scored=[
            {
                "symbol": "AAA",
                "verdict": "undervalued",
                "composite": 1.25,
                "value_z": 2.0,
                "quality_z": 0.5,
                "safety_z": -0.25,
                "momentum_z": 1.0,
                "sector": "tech",
            }
        ],
        closes={"AAA": _series(as_of, [100.0, 110.0])},
        index=_series(as_of, [100.0, 105.0]),
        horizons=(1,),
    )

    row = rows[0]
    assert row["composite"] == 1.25
    assert row["value_z"] == 2.0
    assert row["safety_z"] == -0.25
    assert row["verdict"] == "undervalued"


def test_each_market_is_scored_against_its_own_index() -> None:
    assert BENCHMARK["bist"] == "XU100"
    assert BENCHMARK["us"] == "SPY"


# --- The scorecard cache -----------------------------------------------------


def test_the_cache_is_keyed_by_the_ranking_date_not_a_clock() -> None:
    """The report is a pure function of the stored outcomes, and those change
    exactly when a new ranking is published. A time-based TTL would either serve
    a stale answer after a publication or recompute for no reason before one."""
    import inspect

    from market_data_svc.value_screen import scorer

    source = inspect.getsource(scorer.report)

    assert "latest_as_of" in source
    assert "cached[0] == latest" in source


def test_the_cache_can_be_bypassed_and_cleared() -> None:
    """The worker recomputes deliberately after publishing a ranking, so the
    first reader does not pay; tests need to drop it outright."""
    from market_data_svc.value_screen import scorer

    scorer._CACHE["us"] = (None, [])
    scorer.clear_cache()

    assert scorer._CACHE == {}
    assert "use_cache" in scorer.report.__code__.co_varnames
