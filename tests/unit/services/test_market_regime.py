"""V4 — the market layer: trend, breadth, and how much of the screen to act on.

This layer's one job is to SIZE the ranking, never to gate it. A screen that
stops publishing in a downturn has quietly become a market-timing model, and the
evidence on this platform is that trend-only timing does not survive costs. So
the tests pin the floor as hard as they pin the arithmetic.

The one that actually bit: **an earnings yield is a real yield.** Subtracting a
40% nominal Turkish deposit rate from a 7.6% earnings yield produced an equity
risk premium of MINUS 32%, which reads as a catastrophically overpriced market
and is nothing but the missing inflation term. Against the real deposit rate of
6.5%, the same market is roughly fairly priced.
"""

from __future__ import annotations

from datetime import date

import pytest
from market_data_svc.market_regime import regime
from market_data_svc.market_regime.rates import benchmark_rate, parse_treasury_csv, real_rate

pytestmark = pytest.mark.unit


# --- The inflation term ------------------------------------------------------


def test_the_real_rate_is_fisher_not_subtraction() -> None:
    """At Turkish inflation the difference matters: 45% against 35% is 7.4%
    real, not 10%. Subtracting overstates the reward for holding cash by a
    third — which is the exact comparison this layer exists to get right."""
    assert real_rate(0.45, 0.35) == pytest.approx(0.0741, abs=1e-4)
    assert real_rate(0.4001, 0.315) == pytest.approx(0.0647, abs=1e-4)


def test_a_missing_inflation_leaves_no_real_rate() -> None:
    """Rather than silently returning the nominal one, which would be labelled
    real and read as real."""
    assert real_rate(0.05, None) is None
    assert real_rate(None, 0.03) is None


def test_a_deflation_beyond_total_is_refused() -> None:
    assert real_rate(0.05, -1.5) is None


# --- Treasury -----------------------------------------------------------------


_CSV = """Date,"1 Mo","10 Yr","30 Yr"
01/02/2026,3.72,4.19,4.86
09/04/2026,3.79,4.78,5.24
03/15/2026,3.80,4.40,5.00
"""


def test_the_newest_treasury_row_wins_regardless_of_file_order() -> None:
    """The file happens to be newest-first. Relying on that would silently pin
    the rate to whatever January printed if the order ever changed."""
    parsed = parse_treasury_csv(_CSV)

    assert parsed == (date(2026, 9, 4), pytest.approx(0.0478))


def test_treasury_percentages_become_fractions() -> None:
    """One convention everywhere downstream is what lets an earnings yield and a
    bond yield be subtracted at all."""
    parsed = parse_treasury_csv(_CSV)

    assert parsed is not None
    assert parsed[1] < 1.0


def test_rows_missing_the_tenor_are_skipped() -> None:
    csv_text = 'Date,"10 Yr"\n01/02/2026,\n09/04/2026,4.78\n'

    assert parse_treasury_csv(csv_text) == (date(2026, 9, 4), pytest.approx(0.0478))


# --- TEFAS benchmarks --------------------------------------------------------


def _benchmark(code: str, periyod: int, getiri: float, as_of: date) -> dict[str, object]:
    return {"benchmark_kod": code, "periyod": periyod, "getiri": getiri, "as_of": as_of}


def test_the_annual_horizon_is_selected() -> None:
    """The same benchmark is published for 1, 3, 6, 12, 36 and 60 months. A
    one-month return read as annual understates the alternative twelvefold."""
    rows = [
        _benchmark("MEVDUAT FAIZI", 1, 3.2, date(2026, 8, 31)),
        _benchmark("MEVDUAT FAIZI", 12, 40.01, date(2026, 8, 31)),
    ]

    parsed = benchmark_rate(rows, code="MEVDUAT FAIZI")

    assert parsed is not None
    assert parsed[0] == pytest.approx(0.4001)


def test_the_newest_as_of_wins() -> None:
    rows = [
        _benchmark("TUFE", 12, 28.0, date(2026, 5, 31)),
        _benchmark("TUFE", 12, 31.5, date(2026, 8, 31)),
    ]

    parsed = benchmark_rate(rows, code="TUFE")

    assert parsed is not None
    assert parsed[0] == pytest.approx(0.315)


def test_an_absent_benchmark_is_none() -> None:
    assert benchmark_rate([], code="MEVDUAT FAIZI") is None


# --- Trend -------------------------------------------------------------------


def test_a_short_history_has_no_moving_average() -> None:
    """A 60-day average called a 200-day average is a faster signal wearing a
    slower one's name, and it would flip regimes several times a year."""
    assert regime.moving_average([1.0] * 199) is None
    assert regime.moving_average([2.0] * 200) == 2.0


def test_trend_is_unknown_rather_than_bull_when_unmeasurable() -> None:
    assert regime.classify_trend(None, 100.0) == "unknown"
    assert regime.classify_trend(100.0, None) == "unknown"
    assert regime.classify_trend(110.0, 100.0) == "bull"
    assert regime.classify_trend(90.0, 100.0) == "bear"


# --- The risk budget ---------------------------------------------------------


def test_a_favourable_market_gets_the_full_budget() -> None:
    budget, _reason = regime.risk_budget(trend="bull", breadth=0.8, equity_risk_premium=0.06)

    assert budget == pytest.approx(regime.MAX_RISK_BUDGET)


def test_the_worst_possible_reading_still_leaves_a_floor() -> None:
    """A zero budget is a market call, and three fallible indicators are not
    strong enough to justify one."""
    budget, _reason = regime.risk_budget(trend="bear", breadth=0.0, equity_risk_premium=-0.05)

    assert budget == pytest.approx(regime.MIN_RISK_BUDGET)
    assert budget > 0


def test_each_input_moves_the_budget_in_the_right_direction() -> None:
    full, _ = regime.risk_budget(trend="bull", breadth=0.8, equity_risk_premium=0.06)
    bearish, _ = regime.risk_budget(trend="bear", breadth=0.8, equity_risk_premium=0.06)
    narrow, _ = regime.risk_budget(trend="bull", breadth=0.2, equity_risk_premium=0.06)
    expensive, _ = regime.risk_budget(trend="bull", breadth=0.8, equity_risk_premium=-0.02)

    assert bearish < full
    assert narrow < full
    assert expensive < full


def test_an_unmeasured_input_does_not_vote() -> None:
    """It must not be counted as a bad reading either — a data gap is not a
    bearish signal."""
    measured, _ = regime.risk_budget(trend="bull", breadth=0.8, equity_risk_premium=0.06)
    missing, reason = regime.risk_budget(trend="bull", breadth=None, equity_risk_premium=None)

    assert missing == pytest.approx(measured)
    assert "not measurable" in reason


def test_the_budget_carries_its_reasoning() -> None:
    """A multiplier a reader cannot interrogate is one they will either follow
    blindly or ignore entirely."""
    _budget, reason = regime.risk_budget(trend="bear", breadth=0.3, equity_risk_premium=-0.01)

    assert "200-day" in reason
    assert "participation" in reason
    assert "premium" in reason


def test_trend_alone_never_empties_the_book() -> None:
    """The layer sizes; it does not time. A bear market with broad
    participation and a healthy premium still gets most of the budget."""
    budget, _reason = regime.risk_budget(trend="bear", breadth=0.75, equity_risk_premium=0.05)

    assert budget > 0.6


def test_assess_reports_distance_from_the_average_not_a_flag() -> None:
    """ "Just below" and "half of it" are different situations, and a boolean
    loses the difference."""
    assessed = regime.assess(index_close=110.0, index_ma=100.0, breadth=0.7, equity_risk_premium=0.03)

    assert assessed.index_above_ma_pct == pytest.approx(0.1)
    assert assessed.trend == "bull"
    assert 0 < assessed.risk_budget <= 1.0
