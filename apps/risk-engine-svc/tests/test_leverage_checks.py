"""Tests for the three Phase 4 leverage checks."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from risk_engine_svc.checks import (
    check_drawdown_conditional_leverage,
    check_per_intent_leverage,
    check_portfolio_aggregate_leverage,
)
from risk_engine_svc.config import RiskEngineSettings

from platform_risk.contracts import RiskRequest


@dataclass
class _State:
    """Minimal RiskState shim with fields used by the leverage checks."""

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


def _request(**overrides):
    base = dict(
        symbol="BTC-USDT",
        direction="long",
        strategy_id="example-tsmom-v1-mop-v1",
        quantity=Decimal("0.003"),
        notional_value=Decimal("234"),
        environment="shadow",
        trace_id="trace-test",
    )
    base.update(overrides)
    return RiskRequest(**base)


def _state(**overrides):
    return _State(**overrides)


def _config(**overrides):
    cfg = RiskEngineSettings()
    cfg.max_per_symbol_leverage_default = 20.0
    cfg.max_per_symbol_leverage = {}
    cfg.max_portfolio_aggregate_leverage = 10.0
    cfg.drawdown_conditional_cap_pct = 15.0
    cfg.drawdown_conditional_max_leverage = 3.0
    for k, v in overrides.items():
        setattr(cfg, k, v)
    return cfg


# ---------------------------------------------------------------------------
# check_per_intent_leverage
# ---------------------------------------------------------------------------


def test_per_intent_leverage_none_passes():
    """When request.leverage is None (legacy), the check passes unconditionally."""
    result = check_per_intent_leverage(_request(), _config())
    assert result.passed is True


def test_per_intent_leverage_within_cap_passes():
    result = check_per_intent_leverage(_request(leverage=10.0), _config())
    assert result.passed is True


def test_per_intent_leverage_above_cap_fails():
    result = check_per_intent_leverage(_request(leverage=25.0), _config())
    assert result.passed is False
    assert "25" in result.reason


def test_per_intent_leverage_per_symbol_override():
    cfg = _config()
    cfg.max_per_symbol_leverage = {"BTC-USDT": 50.0}
    result = check_per_intent_leverage(_request(symbol="BTC-USDT", leverage=30.0), cfg)
    assert result.passed is True  # 30 within BTC's 50 override


# ---------------------------------------------------------------------------
# check_portfolio_aggregate_leverage
# ---------------------------------------------------------------------------


def test_portfolio_aggregate_leverage_skip_when_no_equity():
    state = _state(peak_equity=0.0)
    result = check_portfolio_aggregate_leverage(state, _request(leverage=10.0), _config())
    assert result.passed is True
    assert "skipped" in (result.reason or "")


def test_portfolio_aggregate_leverage_within_cap_passes():
    state = _state(peak_equity=100_000.0, gross_exposure=100_000.0)
    # (100000 + 234*10) / 100000 = 1.0234x — well under 10x cap
    result = check_portfolio_aggregate_leverage(state, _request(leverage=10.0), _config())
    assert result.passed is True


def test_portfolio_aggregate_leverage_above_cap_fails():
    state = _state(peak_equity=100_000.0, gross_exposure=900_000.0)
    # Use larger notional to push it over the cap:
    # (900000 + 20000*15) / 100000 = 12.0x > 10x
    result = check_portfolio_aggregate_leverage(
        state,
        _request(notional_value=Decimal("20000"), leverage=15.0),
        _config(),
    )
    assert result.passed is False


# ---------------------------------------------------------------------------
# check_drawdown_conditional_leverage
# ---------------------------------------------------------------------------


def test_drawdown_conditional_under_threshold_passes():
    state = _state(current_drawdown_pct=5.0)
    result = check_drawdown_conditional_leverage(state, _request(leverage=10.0), _config())
    assert result.passed is True


def test_drawdown_conditional_over_threshold_under_lev_passes():
    """DD > 15% but leverage <= 3x -> still passes."""
    state = _state(current_drawdown_pct=20.0)
    result = check_drawdown_conditional_leverage(state, _request(leverage=2.0), _config())
    assert result.passed is True


def test_drawdown_conditional_over_threshold_over_lev_fails():
    """DD > 15% AND leverage > 3x -> fail."""
    state = _state(current_drawdown_pct=20.0)
    result = check_drawdown_conditional_leverage(state, _request(leverage=10.0), _config())
    assert result.passed is False
    assert "drawdown" in (result.reason or "").lower()


def test_drawdown_conditional_no_leverage_field_passes():
    """request.leverage=None -> defaults to 1.0 which is under 3x cap -> pass."""
    state = _state(current_drawdown_pct=20.0)
    result = check_drawdown_conditional_leverage(state, _request(), _config())
    assert result.passed is True
