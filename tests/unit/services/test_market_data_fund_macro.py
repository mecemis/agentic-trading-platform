"""F8 — the macro path, derived from yardsticks already stored.

No new data source. TCMB's EVDS service was checked and refuses without a
registered API key, so the six trailing windows already held for every benchmark
are annualised into a trajectory instead. They are the same series the fund
returns are measured against, so the macro block and the return table cannot
disagree about a number.
"""

from __future__ import annotations

import pytest
from market_data_svc.tefas_funds import macro

pytestmark = pytest.mark.unit


def _rows(**series: dict[int, float]) -> list[dict[str, object]]:
    return [
        {"benchmark_kod": code, "periyod": months, "getiri": value}
        for code, windows in series.items()
        for months, value in windows.items()
    ]


def test_a_cumulative_return_becomes_an_annual_run_rate() -> None:
    # 31.76% over twelve months is already annual.
    assert macro.annualise(31.76, 12) == pytest.approx(31.76)
    # 4.55% over three months implies about 19.5% a year.
    assert macro.annualise(4.55, 3) == pytest.approx(19.5, abs=0.2)


def test_annualising_one_month_magnifies_it() -> None:
    """Gold's last month alone implies 422% a year. The figure is a run-rate,
    which is why the direction call reads the three-month window instead."""
    assert macro.annualise(14.8, 1) > 400.0


def test_direction_is_read_off_the_three_month_window() -> None:
    """Not the one-month one, whose noise is multiplied twelvefold."""
    decelerating = {1: 900.0, 3: 19.0, 12: 32.0}
    assert macro.direction(decelerating) == "yavasliyor"
    accelerating = {3: 59.0, 12: 40.0}
    assert macro.direction(accelerating) == "hizlaniyor"
    assert macro.direction({3: 31.0, 12: 32.0}) == "yatay"


def test_direction_needs_both_windows() -> None:
    assert macro.direction({3: 40.0}) is None


def test_the_cash_hurdle_pairs_inflation_with_the_deposit_rate() -> None:
    """The interesting state is when they diverge. On 2026-08-31 inflation was
    decelerating while the deposit rate accelerated, so the real bar every fund
    must clear was climbing even as prices eased."""
    series = macro.build(
        _rows(
            TUFE={1: 1.78, 3: 4.55, 12: 31.76},
            **{"MEVDUAT FAIZI": {1: 3.85, 3: 12.23, 12: 40.01}},
        )
    )
    hurdle = macro.cash_hurdle(series)
    assert hurdle.enflasyon_yonu == "yavasliyor"
    assert hurdle.reel_faiz == pytest.approx(8.25, abs=0.01)
    # The bar is heading higher than the trailing year says.
    assert hurdle.mevduat_kosu_orani is not None
    assert hurdle.mevduat_kosu_orani > 50.0


def test_a_missing_yardstick_leaves_the_hurdle_incomplete_rather_than_zero() -> None:
    """The deposit rate is simply not published for the longer windows, and a
    zero there would say cash earned nothing."""
    hurdle = macro.cash_hurdle(macro.build(_rows(TUFE={12: 31.76})))
    assert hurdle.enflasyon_12a == pytest.approx(31.76)
    assert hurdle.mevduat_12a is None
    assert hurdle.reel_faiz is None


def test_rows_without_a_value_are_skipped_not_read_as_zero() -> None:
    rows = [{"benchmark_kod": "TUFE", "periyod": 12, "getiri": None}]
    assert macro.build(rows) == {} or macro.build(rows)["TUFE"].donemsel == {}
