"""A missing open-interest reading is an absence, not a reading of zero.

The derivatives poll can write a row carrying positioning (top-trader ratio,
retail accounts, taker flow) but no open interest. The repository used to map
that NULL to ``0.0``, which is a real number, and three separate consumers
believed it:

* the 24h change read a missing numerator as open interest having gone to zero
  — a -100% collapse, and the strongest negative the crowding block can emit;
* the liquidation-fuel model saw the hour AFTER the gap jump from zero to the
  full book and attributed all of it as freshly opened positions;
* ``days_to_cover`` divided the gap and rendered a confident 0.00 into a column.

Found on MOVR-USDT, which showed "open interest -100.0% over 24h" while the raw
feed had it rising 4.58M -> 7.29M over the same window. These tests pin each
consumer to the honest answer: no evidence rather than false evidence.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from market_data_svc.candle_query import CandleRow
from market_data_svc.squeeze.logic import (
    FuelLadder,
    LiquidationTotals,
    OpenInterestPoint,
    _crowding_components,
    _fuel_components,
    compute_squeeze_read,
    model_liquidation_fuel,
)

pytestmark = pytest.mark.unit

BASE = datetime(2026, 8, 28, tzinfo=UTC)
#: 26 hours of open interest climbing steadily — nothing here is bearish.
RISING = [5e6 + i * 8e4 for i in range(26)]


def _oi(values: list[float | None], **extra: float) -> list[OpenInterestPoint]:
    return [OpenInterestPoint(ts=BASE + timedelta(hours=i), oi_base=v, oi_usd=v, **extra) for i, v in enumerate(values)]


def _candles(n: int) -> list[CandleRow]:
    return [
        CandleRow(
            open_time=BASE + timedelta(hours=i),
            open=1.0,
            high=1.02,
            low=0.98,
            close=1.0,
            volume=1e6,
            quote_volume=1e6,
            trade_count=10,
        )
        for i in range(n)
    ]


def _component(points: list[OpenInterestPoint], key: str):
    components, _ = _crowding_components(points, direction="short")
    return next((c for c in components if c.key == key), None)


def test_rising_open_interest_reads_as_rising() -> None:
    """The control. Without it the assertions below could pass on a block that
    simply stopped emitting anything."""
    component = _component(_oi(RISING), "oi_chg_24h")

    assert component is not None
    assert component.value > 0
    assert "+" in component.note


def test_a_missing_newest_reading_emits_nothing_rather_than_minus_100_percent() -> None:
    """The headline bug: one absent row flipped the component from +0.4 to -0.4.

    Guarding only the denominator was the mistake — a missing NUMERATOR is what
    produced "-100.0% over 24h" against a feed that had never fallen.
    """
    assert _component(_oi(RISING[:-1] + [None]), "oi_chg_24h") is None


def test_a_missing_baseline_also_emits_nothing() -> None:
    """The other endpoint. Previously guarded, and it must stay guarded.

    The baseline is ``oi_points[-25]``, which on a 26-point window is index 1 —
    not index 0, which is outside the comparison entirely.
    """
    assert _component(_oi(RISING[:1] + [None] + RISING[2:]), "oi_chg_24h") is None


def test_the_z_score_still_reads_the_surviving_history() -> None:
    """A gap costs the 24h change, not the whole block: the trailing z-score is
    computed over the readings that ARE present, which is why the row looked
    healthy while the change component was fabricating a collapse."""
    _, features = _crowding_components(_oi(RISING[:-1] + [None]), direction="short")

    assert features["oi_z"] is not None


def test_a_gap_does_not_look_like_the_whole_book_opening_at_once() -> None:
    """The hour after a zero-filled gap saw a jump from nothing to the full
    book. On one missing row that inflated the modelled ladder 4.3x."""
    healthy = model_liquidation_fuel(_oi(RISING), _candles(26), direction="short")
    holed = list(RISING)
    holed[20] = None
    gapped = model_liquidation_fuel(_oi(holed), _candles(26), direction="short")

    # The gap hour contributes nothing, so the ladder is slightly SMALLER than
    # the healthy one — never larger, and never by a multiple.
    assert gapped.notional_usd[1] < healthy.notional_usd[1]
    assert gapped.notional_usd[1] > healthy.notional_usd[1] * 0.5


def test_fuel_ratios_are_skipped_rather_than_divided_by_a_gap() -> None:
    components, features = _fuel_components(
        FuelLadder(assumption_based=True, bands_pct=(2.0, 5.0, 10.0), notional_usd=(1e5, 2e5, 3e5)),
        LiquidationTotals(short_usd=1e5),
        direction="short",
        oi_usd=None,
    )

    assert components == []
    assert "modelled_fuel_5pct_over_oi" not in features


def test_days_to_cover_falls_back_to_the_newest_present_reading() -> None:
    """It used to divide the gap and render 0.00 — a displayed column claiming
    the entire book could be covered instantly."""
    candles = _candles(200)
    values = [5e6 + i * 1e4 for i in range(200)]
    positioning = {"toptrader_ls_position": 1.2, "global_ls_account": 1.1, "taker_ls_vol_ratio": 0.9}

    healthy = compute_squeeze_read(candles, _oi(values, **positioning), [], LiquidationTotals(), direction="short")
    gapped = compute_squeeze_read(
        candles, _oi(values[:-1] + [None], **positioning), [], LiquidationTotals(), direction="short"
    )

    assert gapped.features["days_to_cover"] == pytest.approx(healthy.features["days_to_cover"], rel=0.01)
    assert gapped.features["days_to_cover"] > 0


def test_open_interest_missing_throughout_is_reported_as_a_dead_feed() -> None:
    """Positioning without any open interest at all is a half-available block,
    and the operator has to be told rather than shown a quieter score."""
    candles = _candles(200)
    points = _oi([None] * 200, toptrader_ls_position=1.2, global_ls_account=1.1, taker_ls_vol_ratio=0.9)

    read = compute_squeeze_read(candles, points, [], LiquidationTotals(), direction="short")

    assert any("fuel" in note for note in read.notes)
