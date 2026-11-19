"""End-to-end wiring for an operator's percent trailing stop, minus the I/O.

An operator's manual buy arrives here as a position.updated OPEN carrying
``exit_method='trailing_manual'`` and ``trail_distance_bps``. Two seams have to
hold for the stop to be real rather than decorative:

1. ``_maybe_build_trailing_state`` must arm trailing_stop_state from the bps
   distance alone — a manual order has no ATR to offer.
2. ``_maybe_update_trailing_state`` must keep advancing that state on later
   ticks, which it previously refused to do for any state without an
   ``atr_at_entry``.
"""

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from portfolio_state_svc.service import _maybe_build_trailing_state
from portfolio_state_svc.watchdog.models import OpenPositionView
from portfolio_state_svc.watchdog.scheduler import _maybe_update_trailing_state

from platform_events.payloads.portfolio import PositionUpdatedPayload

NOW_ISO = "2026-08-22T00:00:00+00:00"


def _open_event(**overrides) -> PositionUpdatedPayload:
    base: dict = dict(
        position_id="paper:BTC-USDT:manual",
        symbol="BTC-USDT",
        side="long",
        quantity=Decimal("0.01"),
        entry_price=Decimal("100000"),
        current_price=Decimal("100000"),
        unrealised_pnl=Decimal("0"),
        realised_pnl=Decimal("0"),
        strategy_id="manual",
        environment="paper",
        updated_at=datetime.now(UTC),
    )
    base.update(overrides)
    return PositionUpdatedPayload(**base)


@pytest.mark.unit
def test_payload_carries_the_bps_distance() -> None:
    assert _open_event(trail_distance_bps=250).trail_distance_bps == 250
    assert _open_event().trail_distance_bps is None


@pytest.mark.unit
def test_manual_open_arms_trailing_state_from_bps_alone() -> None:
    state = _maybe_build_trailing_state(
        _open_event(exit_method="trailing_manual", trail_distance_bps=200),
        now_iso=NOW_ISO,
    )
    assert state is not None
    assert state["high_water_mark"] == "100000"
    assert state["current_trail_price"] == "98000"
    assert state["trail_distance_bps"] == 200


@pytest.mark.unit
def test_trailing_exit_method_with_no_distance_at_all_arms_nothing() -> None:
    """Incomplete config must stay None rather than become a zero-width trail."""
    assert _maybe_build_trailing_state(_open_event(exit_method="trailing_manual"), now_iso=NOW_ISO) is None


@pytest.mark.unit
def test_barriers_without_a_trailing_exit_method_arm_nothing() -> None:
    """A stop-only manual order gets barrier_state, not a trail."""
    assert _maybe_build_trailing_state(_open_event(exit_method="fixed_sl_tp"), now_iso=NOW_ISO) is None


@pytest.mark.unit
def test_close_event_arms_nothing() -> None:
    assert (
        _maybe_build_trailing_state(
            _open_event(side="flat", exit_method="trailing_manual", trail_distance_bps=200),
            now_iso=NOW_ISO,
        )
        is None
    )


@pytest.mark.asyncio
async def test_watchdog_tick_advances_a_bps_trail_without_an_atr() -> None:
    """The regression that would make a manual trailing stop never move."""
    state = _maybe_build_trailing_state(
        _open_event(exit_method="trailing_manual", trail_distance_bps=200),
        now_iso=NOW_ISO,
    )
    position = OpenPositionView(
        environment="paper",
        venue="binance-global-perp",
        symbol="BTC-USDT",
        strategy_id="manual",
        side="long",
        quantity=0.01,
        avg_entry_price=100000.0,
        current_price=120000.0,
        unrealized_pnl=200.0,
        opened_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        barrier_state=None,
        trailing_stop_state=state,
    )
    db_update_fn = AsyncMock()

    await _maybe_update_trailing_state(position=position, db=AsyncMock(), db_update_fn=db_update_fn)

    db_update_fn.assert_awaited_once()
    new_state = db_update_fn.await_args.kwargs["trailing_stop_state"]
    assert new_state["high_water_mark"] == "120000"
    # 2% of the new high — not the 2000 that 2% of entry would have frozen in.
    assert new_state["current_trail_price"] == "117600"
