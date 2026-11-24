"""Tests for the barrier_breach rule in the watchdog detector.

Phase B Day 4. Pins:

* Time barrier — fires when (now - opened_at) >= max_holding_bars × bar_seconds
* Stop-loss long — fires when current_price <= stop_loss
* Stop-loss short — fires when current_price >= stop_loss
* Take-profit long — fires when current_price >= take_profit
* Take-profit short — fires when current_price <= take_profit
* NULL barrier_state — backward compat, rule skipped, no fire
* Disabled flag — operator can silence the rule for debugging
* Bad data (malformed timestamp / non-decimal SL) — degrades gracefully,
  doesn't crash the watchdog tick

Time barrier is checked FIRST — a stale-but-profitable position closes
on time even before SL/TP swing through.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from portfolio_state_svc.watchdog.detector import (
    DetectorSettings,
    detect_violations,
)
from portfolio_state_svc.watchdog.models import OpenPositionView

_NOW = datetime(2026, 5, 8, 12, 0, 0, tzinfo=UTC)


def _pos(
    *,
    side: str = "long",
    current_price: float = 80.0,
    avg_entry_price: float = 80.0,
    barrier_state: dict | None = None,
    opened_hours_ago: float = 1.0,
    strategy_id: str = "example-breakout-v2",
) -> OpenPositionView:
    return OpenPositionView(
        environment="paper",
        venue="binance-global-perp",
        symbol="SOL-USDT",
        strategy_id=strategy_id,
        side=side,
        quantity=1.0,
        avg_entry_price=avg_entry_price,
        current_price=current_price,
        unrealized_pnl=0.0,
        opened_at=_NOW - timedelta(hours=opened_hours_ago),
        updated_at=_NOW,
        barrier_state=barrier_state,
    )


def _settings(*, enabled: bool = True) -> DetectorSettings:
    return DetectorSettings(
        max_position_age_hours=10000,  # disable other rules
        max_drawdown_pct=10000.0,
        max_cumulative_loss_usd=0.0,
        barrier_enforcement_enabled=enabled,
    )


# ---- Stop-loss ---------------------------------------------------------


@pytest.mark.unit
def test_barrier_stop_loss_long_fires_at_or_below() -> None:
    """LONG position: SL hit when current_price <= stop_loss."""
    barrier_state = {
        "stop_loss": "76.0",
        "take_profit": "88.0",
        "max_holding_bars": 10000,  # don't fire time barrier
        "bar_interval_seconds": 60,
        "opened_at_iso": _NOW.isoformat(),
    }
    p = _pos(side="long", current_price=75.5, barrier_state=barrier_state)

    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    breaches = [v for v in out if v.violation_kind == "barrier_breach"]
    assert len(breaches) == 1
    assert "stop_loss" in breaches[0].detail["reason"]


@pytest.mark.unit
def test_barrier_stop_loss_short_fires_at_or_above() -> None:
    """SHORT position: SL hit when current_price >= stop_loss."""
    barrier_state = {
        "stop_loss": "82000",
        "take_profit": "78000",
        "max_holding_bars": 10000,
        "bar_interval_seconds": 60,
        "opened_at_iso": _NOW.isoformat(),
    }
    p = _pos(
        side="short",
        current_price=82500.0,
        avg_entry_price=80000.0,
        barrier_state=barrier_state,
    )

    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    breaches = [v for v in out if v.violation_kind == "barrier_breach"]
    assert len(breaches) == 1
    assert "stop_loss" in breaches[0].detail["reason"]


# ---- Take-profit -------------------------------------------------------


@pytest.mark.unit
def test_barrier_take_profit_long_fires_at_or_above() -> None:
    """LONG position: TP hit when current_price >= take_profit."""
    barrier_state = {
        "stop_loss": "76.0",
        "take_profit": "88.0",
        "max_holding_bars": 10000,
        "bar_interval_seconds": 60,
        "opened_at_iso": _NOW.isoformat(),
    }
    p = _pos(side="long", current_price=88.5, barrier_state=barrier_state)

    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    breaches = [v for v in out if v.violation_kind == "barrier_breach"]
    assert len(breaches) == 1
    assert "take_profit" in breaches[0].detail["reason"]


@pytest.mark.unit
def test_barrier_take_profit_short_fires_at_or_below() -> None:
    """SHORT position: TP hit when current_price <= take_profit."""
    barrier_state = {
        "stop_loss": "82000",
        "take_profit": "78000",
        "max_holding_bars": 10000,
        "bar_interval_seconds": 60,
        "opened_at_iso": _NOW.isoformat(),
    }
    p = _pos(
        side="short",
        current_price=77500.0,
        avg_entry_price=80000.0,
        barrier_state=barrier_state,
    )

    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    breaches = [v for v in out if v.violation_kind == "barrier_breach"]
    assert len(breaches) == 1
    assert "take_profit" in breaches[0].detail["reason"]


# ---- Time barrier ------------------------------------------------------


@pytest.mark.unit
def test_barrier_time_fires_when_max_bars_exceeded() -> None:
    """Time barrier: fires when (now - opened) / bar_seconds >= max_holding_bars."""
    opened_at = _NOW - timedelta(hours=25)  # 25h on 1h bars > 24-bar max
    barrier_state = {
        "stop_loss": "76.0",
        "take_profit": "88.0",
        "max_holding_bars": 24,
        "bar_interval_seconds": 3600,
        "opened_at_iso": opened_at.isoformat(),
    }
    p = _pos(
        side="long",
        current_price=80.0,  # neither SL nor TP hit
        barrier_state=barrier_state,
        opened_hours_ago=25.0,
    )

    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    breaches = [v for v in out if v.violation_kind == "barrier_breach"]
    assert len(breaches) == 1
    assert "time_barrier" in breaches[0].detail["reason"]


@pytest.mark.unit
def test_barrier_time_checked_before_sl_tp() -> None:
    """Time first: stale-AND-profitable position closes on time, not waiting for TP."""
    opened_at = _NOW - timedelta(hours=25)
    barrier_state = {
        "stop_loss": "76.0",
        "take_profit": "88.0",
        "max_holding_bars": 24,
        "bar_interval_seconds": 3600,
        "opened_at_iso": opened_at.isoformat(),
    }
    # current is past TP — both barriers want to fire. Time wins.
    p = _pos(side="long", current_price=88.5, barrier_state=barrier_state)

    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    breaches = [v for v in out if v.violation_kind == "barrier_breach"]
    assert len(breaches) == 1
    assert "time_barrier" in breaches[0].detail["reason"]


# ---- Skip / disabled ---------------------------------------------------


@pytest.mark.unit
def test_barrier_skipped_when_state_null() -> None:
    """Backward compat: position with NULL barrier_state → no breach fired."""
    p = _pos(side="long", current_price=10.0, barrier_state=None)

    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    breaches = [v for v in out if v.violation_kind == "barrier_breach"]
    assert breaches == []


@pytest.mark.unit
def test_barrier_skipped_when_disabled() -> None:
    """Operator can silence the rule via barrier_enforcement_enabled=False."""
    barrier_state = {
        "stop_loss": "76.0",
        "take_profit": "88.0",
        "max_holding_bars": 24,
        "bar_interval_seconds": 3600,
        "opened_at_iso": _NOW.isoformat(),
    }
    # SL definitely hit — but rule is disabled
    p = _pos(side="long", current_price=70.0, barrier_state=barrier_state)

    out = detect_violations(positions=[p], degraded={}, settings=_settings(enabled=False), now=_NOW)
    breaches = [v for v in out if v.violation_kind == "barrier_breach"]
    assert breaches == []


# ---- Robustness --------------------------------------------------------


@pytest.mark.unit
def test_barrier_handles_malformed_timestamp() -> None:
    """Bad opened_at_iso → time check skipped, SL/TP still evaluated."""
    barrier_state = {
        "stop_loss": "76.0",
        "take_profit": "88.0",
        "max_holding_bars": 24,
        "bar_interval_seconds": 3600,
        "opened_at_iso": "not-a-real-timestamp",
    }
    # SL hit; time check should silently skip and let SL fire
    p = _pos(side="long", current_price=75.0, barrier_state=barrier_state)

    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    breaches = [v for v in out if v.violation_kind == "barrier_breach"]
    assert len(breaches) == 1
    assert "stop_loss" in breaches[0].detail["reason"]


@pytest.mark.unit
def test_barrier_handles_malformed_decimal() -> None:
    """Non-numeric SL → that check skipped, others still evaluate."""
    barrier_state = {
        "stop_loss": "not-a-number",
        "take_profit": "88.0",
        "max_holding_bars": 10000,
        "bar_interval_seconds": 60,
        "opened_at_iso": _NOW.isoformat(),
    }
    # TP hit; SL is malformed and silently skipped
    p = _pos(side="long", current_price=89.0, barrier_state=barrier_state)

    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    breaches = [v for v in out if v.violation_kind == "barrier_breach"]
    assert len(breaches) == 1
    assert "take_profit" in breaches[0].detail["reason"]


# ---- Boundary conditions -----------------------------------------------


@pytest.mark.unit
def test_barrier_holds_strictly_inside_band() -> None:
    """LONG with current strictly between SL and TP: no fire."""
    barrier_state = {
        "stop_loss": "76.0",
        "take_profit": "88.0",
        "max_holding_bars": 10000,  # disable time
        "bar_interval_seconds": 60,
        "opened_at_iso": _NOW.isoformat(),
    }
    p = _pos(side="long", current_price=82.0, barrier_state=barrier_state)

    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    breaches = [v for v in out if v.violation_kind == "barrier_breach"]
    assert breaches == []


@pytest.mark.unit
def test_barrier_detail_includes_full_context() -> None:
    """The Violation.detail carries SL/TP/bars/seconds/current — for log audits."""
    barrier_state = {
        "stop_loss": "76.0",
        "take_profit": "88.0",
        "max_holding_bars": 24,
        "bar_interval_seconds": 3600,
        "opened_at_iso": _NOW.isoformat(),
    }
    p = _pos(side="long", current_price=75.0, barrier_state=barrier_state)

    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    breach = next(v for v in out if v.violation_kind == "barrier_breach")
    assert breach.detail["stop_loss"] == "76.0"
    assert breach.detail["take_profit"] == "88.0"
    assert breach.detail["max_holding_bars"] == 24
    assert breach.detail["bar_interval_seconds"] == 3600
    assert breach.detail["current_price"] == 75.0
    assert "stop_loss" in breach.detail["reason"]
