"""The operator's global risk multiplier reaches the checks.

``PUT /multiplier`` stores the operator's multiplier on the risk state, and
the dashboard shows it. The engine must apply it to every threshold, on top
of the static ``RISK_ENGINE_GLOBAL_RISK_MULTIPLIER`` setting, so tightening
the multiplier actually tightens the gate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

import pytest
from risk_engine_svc.config import RiskEngineSettings
from risk_engine_svc.engine import RiskEngine, effective_config

from platform_risk.contracts import RiskRequest

pytestmark = pytest.mark.unit


@dataclass
class _State:
    kill_switch_active: bool = False
    kill_switch_reason: str | None = None
    maintenance_mode: bool = False
    disabled_symbols: list[str] = field(default_factory=list)
    daily_pnl: float = 0.0
    current_drawdown_pct: float = 10.0  # under 15 %, over 7.5 %
    peak_equity: float = 100_000.0
    open_position_count: int = 0
    gross_exposure: float = 0.0
    net_exposure: float = 0.0
    global_risk_multiplier: float = 1.0


def _request() -> RiskRequest:
    return RiskRequest(
        symbol="BTC-USDT",
        direction="long",
        strategy_id="test",
        quantity=Decimal("0.001"),
        notional_value=Decimal("10"),
        environment="paper",
        trace_id="multiplier-trace",
    )


def _config(static_multiplier: float = 1.0) -> RiskEngineSettings:
    return RiskEngineSettings(max_drawdown_pct=15.0, global_risk_multiplier=static_multiplier)


def _failed(response) -> set[str]:  # noqa: ANN001 - RiskResponse
    return {c.check_name for c in response.checks_failed}


async def test_drawdown_within_the_base_limit_passes() -> None:
    response = await RiskEngine(_config()).evaluate(_request(), _State())

    assert "max_drawdown" not in _failed(response)


async def test_operator_multiplier_tightens_the_drawdown_limit() -> None:
    response = await RiskEngine(_config()).evaluate(_request(), _State(global_risk_multiplier=0.5))

    assert response.verdict == "rejected"
    assert "max_drawdown" in _failed(response)


async def test_static_and_operator_multipliers_compound() -> None:
    # A static tightening is not lost when the operator multiplier is neutral.
    response = await RiskEngine(_config(static_multiplier=0.5)).evaluate(_request(), _State())

    assert "max_drawdown" in _failed(response)


def test_effective_config_multiplies_without_mutating_the_base() -> None:
    base = _config(static_multiplier=0.8)

    effective = effective_config(base, _State(global_risk_multiplier=0.5))

    assert effective.global_risk_multiplier == pytest.approx(0.4)
    assert base.global_risk_multiplier == pytest.approx(0.8)
