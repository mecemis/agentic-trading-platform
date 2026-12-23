"""Editable gate thresholds: the defaults per step, and overrides that touch only editable keys."""

from __future__ import annotations

import dataclasses

import pytest
from evaluation_svc.metrics import (
    EDITABLE_GATES,
    EDITABLE_STAGES,
    EvaluationReport,
    GateResult,
    check_promotion_gates,
    default_thresholds,
)


def _report(**changes: object) -> EvaluationReport:
    base = EvaluationReport(
        total_trades=100,
        winning_trades=70,
        losing_trades=30,
        win_rate=0.70,
        total_pnl=10_000.0,
        total_fees=200.0,
        net_pnl=9_800.0,
        sharpe_ratio=2.5,
        sortino_ratio=3.0,
        calmar_ratio=4.0,
        max_drawdown_pct=3.0,
        max_drawdown_duration_hours=4.0,
        profit_factor=3.0,
        expectancy=98.0,
        avg_win=200.0,
        avg_loss=-100.0,
        avg_slippage_bps=1.0,
        total_slippage_cost=10.0,
        avg_latency_ms=50.0,
        capital_utilization_pct=50.0,
        return_on_capital=9.8,
        max_exposure=20_000.0,
        rolling_sharpe_std=0.3,
        pnl_autocorrelation=0.05,
        is_degraded=False,
        degradation_reason=None,
        drift_flags=[],
        psr=0.99,
        dsr=0.99,
    )
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


def _gate(gates: list[GateResult], name: str) -> GateResult:
    return next(g for g in gates if g.gate_name == name)


@pytest.mark.unit
def test_approval_defaults_to_the_forward_tier() -> None:
    approved = default_thresholds("approved")
    assert approved["min_trades"] == 30
    assert approved["min_sharpe"] == 0.75
    assert approved["max_drawdown_pct"] == 20.0
    assert approved["min_win_rate"] == 0.35
    assert approved["min_profit_factor"] == 1.1
    assert approved["min_psr"] == 0.80
    assert approved["min_dsr"] == 0.70


@pytest.mark.unit
def test_the_first_step_keeps_the_research_tier() -> None:
    backtested = default_thresholds("backtested")
    assert (backtested["min_trades"], backtested["min_sharpe"], backtested["min_dsr"]) == (30, 0.5, 0.50)


@pytest.mark.unit
def test_only_the_two_steps_and_the_seven_risk_gates_are_editable() -> None:
    assert EDITABLE_STAGES == ("backtested", "approved")
    assert set(EDITABLE_GATES) == {
        "min_trades",
        "min_sharpe",
        "max_drawdown_pct",
        "min_win_rate",
        "min_profit_factor",
        "min_psr",
        "min_dsr",
    }
    assert EDITABLE_GATES["min_profit_factor"][1] == 1.0


@pytest.mark.unit
def test_overrides_replace_only_editable_keys() -> None:
    losing = _report(total_trades=6, net_pnl=-50.0)
    gates = check_promotion_gates(losing, "approved", thresholds={"min_trades": 5, "min_net_pnl": -1000})
    assert _gate(gates, "min_trades").passed
    assert not _gate(gates, "min_net_pnl").passed


@pytest.mark.unit
def test_no_overrides_keeps_the_defaults() -> None:
    gates = check_promotion_gates(_report(total_trades=20), "approved")
    assert not _gate(gates, "min_trades").passed
    assert _gate(gates, "min_trades").criteria == {"min_trades": 30}
