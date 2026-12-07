"""Engine-level tests: close intents bypass exposure-capping checks.

The 2026-05-08 watchdog auto-close path surfaced one corner of this
(``check_max_notional`` blocking a $459k close because the per-trade
cap was $200; documented in run-3 §F2). This test suite pins the full
contract: every exposure-capping check that would block an open is
bypassed for close intents, while the always-run checks (kill_switch,
maintenance, stale_data, exchange_health) still apply.

These are engine-level tests; they exercise ``RiskEngine.evaluate``
end-to-end with crafted state to put each capping check into a
"would block" position, then verify the close still passes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

import pytest
from risk_engine_svc.config import RiskEngineSettings
from risk_engine_svc.engine import RiskEngine

from platform_risk.contracts import RiskRequest


@dataclass
class _State:
    """Minimal RiskState shim with all fields used by Tier 1 + Tier 2."""

    kill_switch_active: bool = False
    kill_switch_reason: str | None = None
    maintenance_mode: bool = False
    disabled_symbols: list[str] = field(default_factory=list)
    daily_pnl: float = 0.0
    current_drawdown_pct: float = 0.0
    peak_equity: float = 100_000.0
    open_position_count: int = 0
    gross_exposure: float = 0.0
    net_exposure: float = 0.0
    global_risk_multiplier: float = 1.0


def _open_request(direction: str = "long", notional: float = 100.0) -> RiskRequest:
    return RiskRequest(
        symbol="BTC-USDT",
        direction=direction,
        strategy_id="test",
        quantity=Decimal("1"),
        notional_value=Decimal(str(notional)),
        environment="paper",
        trace_id="test-trace",
    )


def _close_request(direction: str = "close_long", notional: float = 1_000_000.0) -> RiskRequest:
    """Default to a giant notional to ensure capping checks WOULD block if they ran."""
    return RiskRequest(
        symbol="BTC-USDT",
        direction=direction,
        strategy_id="test",
        quantity=Decimal("100"),
        notional_value=Decimal(str(notional)),
        environment="paper",
        trace_id="test-trace",
    )


def _config() -> RiskEngineSettings:
    return RiskEngineSettings(
        max_notional=200.0,  # tight cap → would block any close > $200
        max_position_pct=10.0,
        max_drawdown_pct=15.0,
        max_daily_loss_pct=10.0,
        max_concurrent_positions=2,
        max_gross_exposure_pct=100.0,
        max_net_exposure_pct=80.0,
        global_risk_multiplier=1.0,
    )


def _engine() -> RiskEngine:
    return RiskEngine(_config())


# --- close bypasses each individual capping check ---


@pytest.mark.unit
async def test_close_bypasses_max_notional() -> None:
    """A $1M close passes despite max_notional=$200."""
    engine = _engine()
    state = _State()  # no other constraints
    response = await engine.evaluate(_close_request(notional=1_000_000.0), state, "healthy")
    assert response.verdict == "approved"
    failed = {c.check_name for c in response.checks_failed}
    assert "max_notional" not in failed
    assert "max_position_size" not in failed


@pytest.mark.unit
async def test_close_bypasses_max_daily_loss() -> None:
    """A close passes even when daily PnL is below the loss threshold."""
    engine = _engine()
    state = _State(daily_pnl=-1_000_000.0)  # extreme loss
    response = await engine.evaluate(_close_request(), state, "healthy")
    assert response.verdict == "approved"
    assert "max_daily_loss" not in {c.check_name for c in response.checks_failed}


@pytest.mark.unit
async def test_close_bypasses_max_drawdown() -> None:
    engine = _engine()
    state = _State(current_drawdown_pct=99.0)  # extreme drawdown
    response = await engine.evaluate(_close_request(), state, "healthy")
    assert response.verdict == "approved"
    assert "max_drawdown" not in {c.check_name for c in response.checks_failed}


@pytest.mark.unit
async def test_close_bypasses_max_concurrent_positions() -> None:
    """Close at position-count cap still passes — closing REDUCES count."""
    engine = _engine()
    state = _State(open_position_count=100)  # way over cap of 2
    response = await engine.evaluate(_close_request(), state, "healthy")
    assert response.verdict == "approved"
    assert "max_concurrent_positions" not in {c.check_name for c in response.checks_failed}


@pytest.mark.unit
async def test_close_bypasses_disabled_symbol() -> None:
    """Operator disabled BTC-USDT, but a close on existing BTC-USDT
    position must still flow — closes flatten exposure, matching the
    kill_switch / maintenance precedent of allowing closes through
    'stop trading' modes."""
    engine = _engine()
    state = _State(disabled_symbols=["BTC-USDT"])
    response = await engine.evaluate(_close_request(), state, "healthy")
    assert response.verdict == "approved"
    assert "disabled_symbol" not in {c.check_name for c in response.checks_failed}


@pytest.mark.unit
async def test_close_bypasses_tier2_gross_exposure() -> None:
    engine = _engine()
    state = _State(gross_exposure=999_999_999.0)
    response = await engine.evaluate(_close_request(), state, "healthy")
    assert response.verdict == "approved"
    assert "gross_exposure" not in {c.check_name for c in response.checks_failed}


@pytest.mark.unit
async def test_close_bypasses_tier2_net_exposure() -> None:
    engine = _engine()
    state = _State(net_exposure=999_999_999.0)
    response = await engine.evaluate(_close_request(), state, "healthy")
    assert response.verdict == "approved"
    assert "net_exposure" not in {c.check_name for c in response.checks_failed}


# --- closes still hit always-run checks ---


@pytest.mark.unit
async def test_kill_switch_blocks_opens_not_closes() -> None:
    """Closes pass kill_switch via the per-direction bypass.
    This regression test makes sure the comprehensive bypass doesn't
    accidentally drop the always-run kill_switch entry."""
    engine = _engine()
    state = _State(kill_switch_active=True, kill_switch_reason="emergency")
    # Close passes:
    response = await engine.evaluate(_close_request(), state, "healthy")
    assert response.verdict == "approved"
    # Open still blocked:
    open_response = await engine.evaluate(_open_request("long"), state, "healthy")
    assert open_response.verdict == "rejected"


@pytest.mark.unit
async def test_close_blocked_by_unhealthy_exchange() -> None:
    """Always-run check: if exchange is unhealthy, close still gets rejected.
    Operator's escalation path: re-engage exchange before closing."""
    engine = _engine()
    state = _State()
    response = await engine.evaluate(_close_request(), state, "unhealthy")
    assert response.verdict == "rejected"
    assert any(c.check_name == "exchange_health" for c in response.checks_failed)


# --- opens still go through full check suite ---


@pytest.mark.unit
async def test_open_still_blocked_by_max_notional() -> None:
    """Sanity: opens still hit max_notional. We didn't accidentally drop
    the open path's enforcement."""
    engine = _engine()
    state = _State()
    response = await engine.evaluate(_open_request("long", notional=10_000.0), state, "healthy")
    assert response.verdict == "rejected"
    assert any(c.check_name == "max_notional" for c in response.checks_failed)


@pytest.mark.unit
async def test_open_still_blocked_by_max_concurrent_positions() -> None:
    engine = _engine()
    state = _State(open_position_count=2)  # at cap
    response = await engine.evaluate(_open_request("long"), state, "healthy")
    assert response.verdict == "rejected"
    assert any(c.check_name == "max_concurrent_positions" for c in response.checks_failed)
