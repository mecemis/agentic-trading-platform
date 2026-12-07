"""Unit tests for the kill-switch + maintenance-mode close-bypass.

Pins the contract: when either flag is active, ``close_long`` and
``close_short`` intents must STILL pass the check. Only opening
intents (``long`` / ``short`` / ``buy`` / ``sell``) get rejected.

The 2026-05-09 watchdog auto-close path discovered this when a
take-profit barrier_breach for SOL-USDT was rejected by a stale
kill-switch from a prior test, blocking the legitimate close.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import pytest
from risk_engine_svc.checks import check_kill_switch, check_maintenance_mode

from platform_risk.contracts import RiskRequest


@dataclass
class _State:
    """Minimal RiskState shim — the checks only read these fields."""

    kill_switch_active: bool = False
    kill_switch_reason: str | None = None
    maintenance_mode: bool = False
    disabled_symbols: list[str] | None = None
    global_risk_multiplier: float = 1.0


def _req(direction: str) -> RiskRequest:
    return RiskRequest(
        symbol="BTC-USDT",
        direction=direction,
        strategy_id="test",
        quantity=Decimal("1"),
        notional_value=Decimal("100"),
        environment="paper",
        trace_id="test-trace",
    )


# --- kill switch ---


@pytest.mark.unit
def test_kill_switch_rejects_long_open() -> None:
    state = _State(kill_switch_active=True, kill_switch_reason="emergency")
    result = check_kill_switch(_req("long"), state)
    assert result.passed is False
    assert "Kill switch" in (result.reason or "")


@pytest.mark.unit
def test_kill_switch_rejects_short_open() -> None:
    state = _State(kill_switch_active=True, kill_switch_reason="emergency")
    result = check_kill_switch(_req("short"), state)
    assert result.passed is False


@pytest.mark.unit
def test_kill_switch_allows_close_long() -> None:
    """Take-profit / stop-loss / barrier-breach close on a long must
    pass even with kill switch active. Closes flatten exposure."""
    state = _State(kill_switch_active=True, kill_switch_reason="emergency")
    result = check_kill_switch(_req("close_long"), state)
    assert result.passed is True
    assert "close intent allowed" in (result.reason or "").lower()


@pytest.mark.unit
def test_kill_switch_allows_close_short() -> None:
    """Same for closing a short."""
    state = _State(kill_switch_active=True, kill_switch_reason="emergency")
    result = check_kill_switch(_req("close_short"), state)
    assert result.passed is True


@pytest.mark.unit
def test_kill_switch_inactive_passes_all_directions() -> None:
    """When kill switch is OFF, every direction passes the check."""
    state = _State(kill_switch_active=False)
    for d in ("long", "short", "close_long", "close_short"):
        result = check_kill_switch(_req(d), state)
        assert result.passed is True, f"failed for direction={d}"


# --- maintenance mode ---


@pytest.mark.unit
def test_maintenance_rejects_long_open() -> None:
    state = _State(maintenance_mode=True)
    result = check_maintenance_mode(_req("long"), state)
    assert result.passed is False


@pytest.mark.unit
def test_maintenance_allows_close_long() -> None:
    """Graceful wind-down: closes flow during maintenance."""
    state = _State(maintenance_mode=True)
    result = check_maintenance_mode(_req("close_long"), state)
    assert result.passed is True


@pytest.mark.unit
def test_maintenance_allows_close_short() -> None:
    state = _State(maintenance_mode=True)
    result = check_maintenance_mode(_req("close_short"), state)
    assert result.passed is True


@pytest.mark.unit
def test_maintenance_inactive_passes_all_directions() -> None:
    state = _State(maintenance_mode=False)
    for d in ("long", "short", "close_long", "close_short"):
        result = check_maintenance_mode(_req(d), state)
        assert result.passed is True, f"failed for direction={d}"
