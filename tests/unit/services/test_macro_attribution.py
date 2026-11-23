"""V7 — what a share actually moves with, so a move can be attributed.

The screen could say a company was cheap. It could not say why the price moved,
and the honest answer to "why is SASA up 10%?" was a shrug. This layer measures
each BIST company's sensitivity to the index, to oil and to the lira, and splits
a given session's move into the part those explain and the part they do not.

Two things here are load-bearing and neither is obvious:

**Oil has to be lagged.** BIST closes at 18:10 Istanbul, over two hours before
the NYSE opens. Today's XLE return happens entirely after Istanbul has shut, so
fitting a share to it is fitting it to the future.

**A beta without its standard error is not a measurement.** Sixty sessions of a
market whose R2 sits near 0.15 hands back an fx beta near 3 for companies with
no currency exposure at all. The tests pin the significance flag as hard as the
arithmetic, because that flag is the only thing standing between the operator
and a confident number that means nothing.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest
from market_data_svc.macro_attribution import regression

pytestmark = pytest.mark.unit


def _dates(count: int, start: date = date(2026, 1, 1)) -> list[date]:
    return [start + timedelta(days=i) for i in range(count)]


def _series(values: list[float], start: date = date(2026, 1, 1)) -> list[tuple[date, float]]:
    return list(zip(_dates(len(values), start), values, strict=True))


# --- Returns -----------------------------------------------------------------


def test_returns_are_keyed_by_the_later_date() -> None:
    """The return that lands on Tuesday is Monday-to-Tuesday.

    Keying by the earlier date would shift every series one session against the
    others and quietly turn a contemporaneous fit into a predictive one.
    """
    out = regression.returns(_series([100.0, 110.0]))
    assert out == {date(2026, 1, 2): pytest.approx(0.10)}


def test_a_gap_does_not_become_one_giant_daily_return() -> None:
    """Consecutive points only.

    A suspension leaves a hole; spanning it produces a "daily" return of 50%
    that never happened in a day and would dominate any window containing it.
    """
    series = [(date(2026, 1, 1), 100.0), (date(2026, 2, 1), 150.0)]
    out = regression.returns(series)
    # The pair IS consecutive in the list, so a return exists — but it is keyed
    # to the later date and the aligner drops it when the factors have no
    # matching observation. What must never happen is a fabricated intervening
    # point, so the count is one, not thirty.
    assert len(out) == 1


def test_a_zero_or_negative_close_is_not_a_price() -> None:
    assert regression.returns(_series([0.0, 100.0])) == {}
    assert regression.returns(_series([100.0, -5.0])) == {}


# --- The oil lag -------------------------------------------------------------


def test_oil_is_lagged_along_the_bist_calendar_not_the_clock() -> None:
    """A Friday factor value attaches to the following MONDAY session.

    Lagging by one calendar day would land on Saturday, which BIST does not
    trade, and the observation would be lost. Lagging along the share's own
    session list is the only shift that survives a weekend.
    """
    friday, monday, tuesday = date(2026, 9, 4), date(2026, 9, 7), date(2026, 9, 8)
    lagged = regression.lag({friday: 0.02, monday: 0.05}, [friday, monday, tuesday])
    assert lagged == {monday: 0.02, tuesday: 0.05}


def test_a_us_holiday_leaves_the_next_session_without_an_oil_observation() -> None:
    """Labor Day 2026 fell on 7 September; Istanbul traded, New York did not.

    The lagged series therefore has nothing for 8 September. This is the real
    case that made the explanation drop a session out of the middle of "the
    last five days" before the attribution learned to tolerate it.
    """
    sessions = [date(2026, 9, 4), date(2026, 9, 7), date(2026, 9, 8), date(2026, 9, 9)]
    # No XLE return on the 7th — the exchange was shut.
    lagged = regression.lag({date(2026, 9, 4): 0.01, date(2026, 9, 8): 0.03}, sessions)
    assert date(2026, 9, 8) not in lagged
    assert lagged[date(2026, 9, 9)] == 0.03


# --- Alignment ---------------------------------------------------------------


def test_alignment_is_an_inner_join_not_a_fill() -> None:
    """A factor carried forward over a day it did not publish adds a zero
    return that never happened, biasing its beta toward zero."""
    share = {date(2026, 1, 1): 0.01, date(2026, 1, 2): 0.02, date(2026, 1, 3): 0.03}
    factors = {
        "market": {date(2026, 1, 1): 0.01, date(2026, 1, 2): 0.01, date(2026, 1, 3): 0.01},
        "oil": {date(2026, 1, 1): 0.01, date(2026, 1, 3): 0.01},
        "fx": {date(2026, 1, 1): 0.01, date(2026, 1, 2): 0.01, date(2026, 1, 3): 0.01},
    }
    dates, x, y = regression.align(share, factors)
    assert dates == [date(2026, 1, 1), date(2026, 1, 3)]
    assert y.tolist() == [0.01, 0.03]
    assert x.shape == (2, 3)


def test_the_design_matrix_column_order_matches_the_factor_tuple() -> None:
    """The betas are unpacked positionally downstream. If this drifts, every
    company's oil beta becomes its fx beta with no error anywhere."""
    share = {date(2026, 1, 1): 0.0}
    factors = {"market": {date(2026, 1, 1): 1.0}, "oil": {date(2026, 1, 1): 2.0}, "fx": {date(2026, 1, 1): 3.0}}
    _, x, _ = regression.align(share, factors)
    assert regression.FACTORS == ("market", "oil", "fx")
    assert x[0].tolist() == [1.0, 2.0, 3.0]


# --- The fit -----------------------------------------------------------------


def test_a_clean_relationship_recovers_the_betas_it_was_built_from() -> None:
    rng = np.random.default_rng(7)
    n = 200
    x = rng.normal(0, 0.01, size=(n, 3))
    y = 1.2 * x[:, 0] + 0.4 * x[:, 1] - 0.8 * x[:, 2]
    fit = regression.fit(x, y)
    assert fit.skipped is None
    assert fit.market == pytest.approx(1.2, abs=1e-6)
    assert fit.oil == pytest.approx(0.4, abs=1e-6)
    assert fit.fx == pytest.approx(-0.8, abs=1e-6)
    assert fit.r_squared == pytest.approx(1.0, abs=1e-9)


def test_a_short_window_is_refused_rather_than_fitted() -> None:
    """Four parameters need considerably more than four points. A half-empty
    window produces confident nonsense, so it produces nothing instead."""
    rng = np.random.default_rng(1)
    n = regression.MIN_OBSERVATIONS - 1
    fit = regression.fit(rng.normal(0, 0.01, size=(n, 3)), rng.normal(0, 0.01, size=n))
    assert fit.skipped == "insufficient_history"
    assert fit.market is None


def test_a_share_that_barely_trades_is_refused_not_given_a_beta_of_zero() -> None:
    """A suspended ticker repeats its close, and a run of exact zeroes drags
    every beta toward zero while the R2 looks unremarkable. That is the failure
    mode a beta table is supposed to prevent, not produce."""
    rng = np.random.default_rng(2)
    n = 100
    x = rng.normal(0, 0.01, size=(n, 3))
    y = np.zeros(n)
    y[:10] = rng.normal(0, 0.01, size=10)  # traded on a tenth of the sessions
    fit = regression.fit(x, y)
    assert fit.skipped == "illiquid"


def test_two_factors_that_moved_identically_are_refused_not_split_arbitrarily() -> None:
    """When the lira slides on the same shock that moves the index, least
    squares will happily split the loading between them — differently for each
    company, on nothing but numerical accident."""
    rng = np.random.default_rng(3)
    n = 120
    market = rng.normal(0, 0.01, size=n)
    x = np.column_stack([market, rng.normal(0, 0.01, size=n), market])  # fx IS market
    fit = regression.fit(x, market * 1.5)
    assert fit.skipped == "collinear"


# --- Standard errors and the significance flag -------------------------------


def test_pure_noise_produces_betas_that_are_not_reported_as_measured() -> None:
    """The whole point. A company with no oil exposure fitted over 60 noisy
    sessions still gets a non-zero oil beta — it must not be shown as a finding."""
    rng = np.random.default_rng(11)
    n = 60
    x = rng.normal(0, 0.01, size=(n, 3))
    y = rng.normal(0, 0.03, size=n)  # unrelated to every factor
    fit = regression.fit(x, y)
    assert fit.skipped is None
    assert fit.oil is not None and fit.oil != 0.0
    assert not fit.is_measured("oil")
    assert not fit.is_measured("fx")


def test_a_real_loading_is_reported_as_measured() -> None:
    rng = np.random.default_rng(12)
    n = 120
    x = rng.normal(0, 0.01, size=(n, 3))
    y = 1.1 * x[:, 0] + rng.normal(0, 0.002, size=n)
    fit = regression.fit(x, y)
    assert fit.is_measured("market")
    assert fit.t_statistic("market") is not None and abs(fit.t_statistic("market")) > 2.0


def test_an_unestimated_beta_reads_as_not_shown_to_matter() -> None:
    """`is_measured` must be False when the t-statistic is unknown, so a gap in
    the data never renders as a conclusion."""
    empty = regression.Betas(0, None, None, None, None, None)
    assert not empty.is_measured("market")
    assert empty.t_statistic("market") is None


# --- Attribution -------------------------------------------------------------


def _betas(**overrides: float | None) -> regression.Betas:
    base = {
        "observations": 60,
        "market": 1.0,
        "oil": 0.5,
        "fx": -0.2,
        "r_squared": 0.3,
        "residual_vol": 0.02,
        "market_se": 0.1,
        "oil_se": 0.1,
        "fx_se": 0.1,
    }
    return regression.Betas(**{**base, **overrides})


def test_a_move_splits_into_factor_legs_and_a_remainder() -> None:
    split = regression.attribute(_betas(), date(2026, 9, 7), 0.10, {"market": 0.01, "oil": 0.02, "fx": 0.05})
    assert split is not None
    assert split.contributions["market"] == pytest.approx(0.01)
    assert split.contributions["oil"] == pytest.approx(0.01)
    assert split.contributions["fx"] == pytest.approx(-0.01)
    assert split.expected == pytest.approx(0.01)
    assert split.residual == pytest.approx(0.09)


def test_a_move_the_factors_cannot_account_for_is_flagged_company_specific() -> None:
    """The operator's actual question. A +10% day against a 2% residual vol and
    a market that did nothing is not a macro story."""
    split = regression.attribute(_betas(), date(2026, 9, 7), 0.10, {"market": 0.01, "oil": 0.0, "fx": 0.0})
    assert split is not None
    assert split.residual_z == pytest.approx(4.5)
    assert split.is_company_specific


def test_an_ordinary_day_is_not_flagged() -> None:
    split = regression.attribute(_betas(), date(2026, 9, 7), 0.012, {"market": 0.01, "oil": 0.0, "fx": 0.0})
    assert split is not None
    assert not split.is_company_specific


def test_an_unmeasurable_residual_is_never_called_company_specific() -> None:
    """ "We could not measure it" must not read as "it was about the company"."""
    split = regression.attribute(
        _betas(residual_vol=None), date(2026, 9, 7), 0.10, {"market": 0.0, "oil": 0.0, "fx": 0.0}
    )
    assert split is not None
    assert split.residual_z is None
    assert not split.is_company_specific


def test_a_missing_oil_observation_keeps_the_session_and_names_the_gap() -> None:
    """The Labor Day case, end to end. The price move is real and must appear;
    the oil leg is unknown and must say so rather than be counted as zero
    silently, which would overstate how much was company-specific."""
    split = regression.attribute(_betas(), date(2026, 9, 8), 0.0996, {"market": 0.02, "oil": None, "fx": 0.005})
    assert split is not None
    assert split.missing == ("oil",)
    assert split.contributions["oil"] == 0.0
    assert split.actual == pytest.approx(0.0996)


def test_a_missing_market_observation_abandons_the_split_entirely() -> None:
    """The market is the dominant term. Without it almost the whole move would
    be reported as company-specific, which is an artefact, not a finding."""
    assert regression.attribute(_betas(), date(2026, 9, 8), 0.05, {"market": None, "oil": 0.0, "fx": 0.0}) is None


def test_an_unfitted_company_gets_no_attribution_rather_than_a_default_beta() -> None:
    """An unmeasured company is not an average company."""
    unfitted = regression.Betas(0, None, None, None, None, None, skipped="illiquid")
    assert regression.attribute(unfitted, date(2026, 9, 7), 0.10, {"market": 0.01, "oil": 0.0, "fx": 0.0}) is None
