"""Pure-function tests for the PROPORTIONAL (basis-point) trailing distance.

The ATR form of the trail is a fixed width in quote units, set once from the
entry bar. Operator-set manual stops have no entry bar to take an ATR from and
mean something different by "2%": a distance that stays 2% however far the
position runs. These tests pin that difference, because a bps trail that
silently behaved like a fixed one would tighten as price climbed and stop out
a winner early.
"""

from decimal import Decimal

import pytest
from portfolio_state_svc.watchdog.trailing import (
    compute_trail_price,
    initialize_trailing_state,
    is_trail_breached,
    update_high_water_mark,
)


def test_initialize_long_with_bps_distance():
    state = initialize_trailing_state(
        side="long",
        entry_price=Decimal("100"),
        trail_distance_bps=200,  # 2%
        now_iso="2026-08-22T00:00:00Z",
    )
    assert state["high_water_mark"] == "100"
    assert state["current_trail_price"] == "98"
    assert state["trail_distance_bps"] == 200
    assert state["atr_at_entry"] is None


def test_initialize_short_with_bps_distance():
    state = initialize_trailing_state(
        side="short",
        entry_price=Decimal("100"),
        trail_distance_bps=200,
        now_iso="2026-08-22T00:00:00Z",
    )
    assert state["current_trail_price"] == "102"


def test_bps_trail_stays_proportional_as_the_position_runs():
    """The whole point of bps: 2% at entry is still 2% at a 2x."""
    state = initialize_trailing_state(
        side="long",
        entry_price=Decimal("100"),
        trail_distance_bps=200,
        now_iso="2026-08-22T00:00:00Z",
    )
    state = update_high_water_mark(state=state, side="long", current_price=Decimal("200"))
    assert state["high_water_mark"] == "200"
    # Proportional: 2% of the NEW high, not the 2 quote units 2% of entry was.
    assert state["current_trail_price"] == "196"


def test_atr_trail_stays_fixed_width_as_the_position_runs():
    """Contrast case — the strategy form is a constant quote-unit distance."""
    state = initialize_trailing_state(
        side="long",
        entry_price=Decimal("100"),
        atr=Decimal("1"),
        trail_atr_mult=2.0,
        now_iso="2026-08-22T00:00:00Z",
    )
    state = update_high_water_mark(state=state, side="long", current_price=Decimal("200"), atr=Decimal("1"))
    assert state["current_trail_price"] == "198"  # still 2 units behind, now 1%


def test_bps_wins_when_both_distances_are_present():
    state = initialize_trailing_state(
        side="long",
        entry_price=Decimal("100"),
        atr=Decimal("10"),
        trail_atr_mult=2.0,
        trail_distance_bps=100,
        now_iso="2026-08-22T00:00:00Z",
    )
    assert state["current_trail_price"] == "99"  # 1% wins over 2 x ATR = 20


def test_bps_state_needs_no_atr_to_advance():
    """The scheduler passes atr=None for a bps state; it must still advance."""
    state = initialize_trailing_state(
        side="long",
        entry_price=Decimal("100"),
        trail_distance_bps=250,
        now_iso="2026-08-22T00:00:00Z",
    )
    advanced = update_high_water_mark(state=state, side="long", current_price=Decimal("120"))
    assert advanced is not state
    assert advanced["current_trail_price"] == "117"


def test_no_advance_returns_the_same_object_so_the_tick_skips_the_write():
    state = initialize_trailing_state(
        side="long",
        entry_price=Decimal("100"),
        trail_distance_bps=200,
        now_iso="2026-08-22T00:00:00Z",
    )
    assert update_high_water_mark(state=state, side="long", current_price=Decimal("99")) is state


def test_state_with_no_usable_distance_is_left_alone_rather_than_guessed_at():
    """A legacy row with neither distance must not get an invented trail."""
    broken = {"high_water_mark": "100", "current_trail_price": "98"}
    assert update_high_water_mark(state=broken, side="long", current_price=Decimal("150")) is broken


def test_initialize_without_any_distance_is_an_error():
    with pytest.raises(ValueError, match="trail_distance_bps"):
        initialize_trailing_state(
            side="long",
            entry_price=Decimal("100"),
            now_iso="2026-08-22T00:00:00Z",
        )


def test_compute_trail_price_uses_the_bps_distance_off_the_hwm():
    state = initialize_trailing_state(
        side="long",
        entry_price=Decimal("100"),
        trail_distance_bps=500,
        now_iso="2026-08-22T00:00:00Z",
    )
    state = update_high_water_mark(state=state, side="long", current_price=Decimal("400"))
    assert compute_trail_price(state=state, side="long") == Decimal("380")


def test_breach_fires_once_price_falls_back_to_the_proportional_trail():
    state = initialize_trailing_state(
        side="long",
        entry_price=Decimal("100"),
        trail_distance_bps=200,
        now_iso="2026-08-22T00:00:00Z",
    )
    state = update_high_water_mark(state=state, side="long", current_price=Decimal("150"))
    trail = Decimal(state["current_trail_price"])
    assert trail == Decimal("147")
    assert not is_trail_breached(side="long", current_price=Decimal("148"), trail_price=trail)
    assert is_trail_breached(side="long", current_price=Decimal("147"), trail_price=trail)
