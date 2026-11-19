"""Pure-function tests for trailing-stop math (no DB, no I/O).

These functions are the deterministic kernel of Phase 2; the watchdog
detector wraps them in DB queries.
"""

from decimal import Decimal

from portfolio_state_svc.watchdog.trailing import (
    compute_trail_price,
    initialize_trailing_state,
    is_trail_breached,
    update_high_water_mark,
)


def test_initialize_long_trailing_state():
    state = initialize_trailing_state(
        side="long",
        entry_price=Decimal("78000"),
        atr=Decimal("500"),
        trail_atr_mult=2.0,
        now_iso="2026-05-18T00:00:00Z",
    )
    assert state["high_water_mark"] == "78000"
    assert state["trail_atr_mult"] == 2.0
    assert state["current_trail_price"] == "77000"  # entry - 2 * atr
    assert state["atr_at_entry"] == "500"


def test_initialize_short_trailing_state():
    state = initialize_trailing_state(
        side="short",
        entry_price=Decimal("78000"),
        atr=Decimal("500"),
        trail_atr_mult=2.0,
        now_iso="2026-05-18T00:00:00Z",
    )
    assert state["high_water_mark"] == "78000"  # for shorts, this is the LOW water (best price)
    assert state["current_trail_price"] == "79000"  # entry + 2 * atr
    assert state["atr_at_entry"] == "500"


def test_update_high_water_mark_long_advances():
    """When price moves up on a long, HWM advances and trail tightens."""
    state = {
        "high_water_mark": "78000",
        "trail_atr_mult": 2.0,
        "current_trail_price": "77000",
    }
    new_state = update_high_water_mark(
        state=state,
        side="long",
        current_price=Decimal("79000"),
        atr=Decimal("500"),
    )
    assert new_state["high_water_mark"] == "79000"
    assert new_state["current_trail_price"] == "78000"  # 79000 - 2*500


def test_update_high_water_mark_long_does_not_retreat():
    """When price falls below HWM, HWM stays — trail never relaxes."""
    state = {
        "high_water_mark": "79000",
        "trail_atr_mult": 2.0,
        "current_trail_price": "78000",
    }
    new_state = update_high_water_mark(
        state=state,
        side="long",
        current_price=Decimal("78500"),
        atr=Decimal("500"),
    )
    assert new_state["high_water_mark"] == "79000"  # unchanged
    assert new_state["current_trail_price"] == "78000"  # unchanged


def test_update_high_water_mark_short_advances():
    state = {
        "high_water_mark": "78000",  # for short, lower is better
        "trail_atr_mult": 2.0,
        "current_trail_price": "79000",
    }
    new_state = update_high_water_mark(
        state=state,
        side="short",
        current_price=Decimal("77000"),
        atr=Decimal("500"),
    )
    assert new_state["high_water_mark"] == "77000"
    assert new_state["current_trail_price"] == "78000"  # 77000 + 2*500


def test_is_trail_breached_long():
    assert is_trail_breached(side="long", current_price=Decimal("76999"), trail_price=Decimal("77000")) is True
    assert is_trail_breached(side="long", current_price=Decimal("77001"), trail_price=Decimal("77000")) is False
    # Touch == breach
    assert is_trail_breached(side="long", current_price=Decimal("77000"), trail_price=Decimal("77000")) is True


def test_is_trail_breached_short():
    assert is_trail_breached(side="short", current_price=Decimal("79001"), trail_price=Decimal("79000")) is True
    assert is_trail_breached(side="short", current_price=Decimal("78999"), trail_price=Decimal("79000")) is False


def test_compute_trail_price_long():
    """compute_trail_price re-derives the trail from HWM + ATR (used when ATR changes between ticks)."""
    state = {"high_water_mark": "79000", "trail_atr_mult": 2.0}
    trail = compute_trail_price(state=state, side="long", atr=Decimal("500"))
    assert trail == Decimal("78000")


def test_compute_trail_price_short():
    state = {"high_water_mark": "77000", "trail_atr_mult": 2.0}
    trail = compute_trail_price(state=state, side="short", atr=Decimal("500"))
    assert trail == Decimal("78000")
