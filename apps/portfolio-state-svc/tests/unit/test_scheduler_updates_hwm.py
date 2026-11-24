"""Test that the watchdog scheduler advances HWM on each tick before detection."""

from datetime import UTC
from unittest.mock import AsyncMock

import pytest
from portfolio_state_svc.watchdog.models import OpenPositionView
from portfolio_state_svc.watchdog.scheduler import _maybe_update_trailing_state


def _make_position(*, side: str, current_price: float, trailing_stop_state):
    from datetime import datetime

    return OpenPositionView(
        environment="paper",
        venue="binance-global-perp",
        symbol="BTC-USDT",
        strategy_id="example-tsmom-v1",
        side=side,
        quantity=0.01,
        avg_entry_price=78000.0,
        current_price=current_price,
        unrealized_pnl=0.0,
        opened_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        barrier_state=None,
        trailing_stop_state=trailing_stop_state,
    )


@pytest.mark.asyncio
async def test_scheduler_advances_hwm_when_price_favorable():
    """Long position; price moved from $78k → $79k; HWM should update and persist."""
    pos = _make_position(
        side="long",
        current_price=79000.0,
        trailing_stop_state={
            "high_water_mark": "78000",
            "trail_atr_mult": 2.0,
            "current_trail_price": "77000",
            "atr_at_entry": "500",
        },
    )
    db = AsyncMock()
    db_update_fn = AsyncMock()

    await _maybe_update_trailing_state(position=pos, db=db, db_update_fn=db_update_fn)

    db_update_fn.assert_awaited_once()
    kwargs = db_update_fn.await_args.kwargs
    assert kwargs["environment"] == "paper"
    assert kwargs["symbol"] == "BTC-USDT"
    assert kwargs["strategy_id"] == "example-tsmom-v1"
    new_state = kwargs["trailing_stop_state"]
    assert new_state["high_water_mark"] == "79000"
    assert new_state["current_trail_price"] == "78000"  # 79000 - 2*500


@pytest.mark.asyncio
async def test_scheduler_skips_update_when_no_state():
    """Position without trailing_stop_state — no DB call."""
    pos = _make_position(side="long", current_price=79000.0, trailing_stop_state=None)
    db = AsyncMock()
    db_update_fn = AsyncMock()
    await _maybe_update_trailing_state(position=pos, db=db, db_update_fn=db_update_fn)
    db_update_fn.assert_not_awaited()


@pytest.mark.asyncio
async def test_scheduler_skips_update_when_no_advance():
    """Long position; price below current HWM — no DB call (no-op tick)."""
    pos = _make_position(
        side="long",
        current_price=78500.0,
        trailing_stop_state={
            "high_water_mark": "79000",
            "trail_atr_mult": 2.0,
            "current_trail_price": "78000",
            "atr_at_entry": "500",
        },
    )
    db = AsyncMock()
    db_update_fn = AsyncMock()
    await _maybe_update_trailing_state(position=pos, db=db, db_update_fn=db_update_fn)
    db_update_fn.assert_not_awaited()


@pytest.mark.asyncio
async def test_scheduler_skips_update_when_atr_missing_from_state():
    """Legacy state with no atr_at_entry — skip (can't recompute trail)."""
    pos = _make_position(
        side="long",
        current_price=79000.0,
        trailing_stop_state={
            "high_water_mark": "78000",
            "trail_atr_mult": 2.0,
            "current_trail_price": "77000",
            # No atr_at_entry
        },
    )
    db = AsyncMock()
    db_update_fn = AsyncMock()
    await _maybe_update_trailing_state(position=pos, db=db, db_update_fn=db_update_fn)
    db_update_fn.assert_not_awaited()
