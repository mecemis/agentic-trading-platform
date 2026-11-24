"""Unit tests for the min_dsr promotion gate added to check_promotion_gates."""

from __future__ import annotations

import pytest
from evaluation_svc.metrics import EvaluationReport, GateResult, _gate_thresholds, check_promotion_gates


def _baseline_report(*, dsr: float | None, psr: float | None = 0.99) -> EvaluationReport:
    """A report sized to pass non-DSR gates so we can isolate the DSR gate."""
    return EvaluationReport(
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
        psr=psr,
        dsr=dsr,
    )


def _find_gate(gates: list[GateResult], name: str) -> GateResult:
    for g in gates:
        if g.gate_name == name:
            return g
    raise AssertionError(f"gate {name!r} not present in {[g.gate_name for g in gates]}")


@pytest.mark.unit
def test_gate_passes_when_dsr_above_threshold() -> None:
    report = _baseline_report(dsr=0.65)
    gates = check_promotion_gates(report, "backtested")
    dsr_gate = _find_gate(gates, "min_dsr")
    assert dsr_gate.passed is True
    assert dsr_gate.criteria == {"min_dsr": _gate_thresholds("backtested")["min_dsr"]}
    assert dsr_gate.actual == {"dsr": 0.65}
    assert dsr_gate.reason is None


@pytest.mark.unit
def test_gate_fails_when_dsr_below_threshold() -> None:
    threshold = _gate_thresholds("sh_validated")["min_dsr"]
    value = round(threshold - 0.1, 2)
    report = _baseline_report(dsr=value)
    gates = check_promotion_gates(report, "sh_validated")
    gate = _find_gate(gates, "min_dsr")
    assert gate.passed is False
    assert gate.criteria == {"min_dsr": threshold}
    assert gate.actual == {"dsr": value}
    assert gate.reason is not None


@pytest.mark.unit
def test_gate_fails_closed_when_dsr_is_none() -> None:
    """Fail-closed: missing cohort data cannot satisfy the gate."""
    report = _baseline_report(dsr=None)
    gates = check_promotion_gates(report, "backtested")
    dsr_gate = _find_gate(gates, "min_dsr")
    assert dsr_gate.passed is False
    assert dsr_gate.actual == {"dsr": None}
    assert dsr_gate.reason is not None


@pytest.mark.unit
def test_gate_threshold_scales_per_stage() -> None:
    """Each stage reports its ladder threshold, and thresholds never loosen toward LIVE."""
    report = _baseline_report(dsr=0.0)
    seen = []
    for stage in ("backtested", "wf_validated", "sb_validated", "sh_validated", "approved", "live"):
        gate = _find_gate(check_promotion_gates(report, stage), "min_dsr")
        expected = _gate_thresholds(stage)["min_dsr"]
        assert gate.criteria == {"min_dsr": expected}, stage
        seen.append(expected)
    assert seen == sorted(seen)
    assert seen[0] < seen[-1]


@pytest.mark.unit
def test_gate_min_dsr_in_thresholds_dict() -> None:
    """Every per-stage thresholds dict must include min_dsr.

    This guards against silently dropping the key on a future refactor;
    the gate would otherwise raise KeyError at runtime.
    """
    report = _baseline_report(dsr=0.99)
    for stage in ("backtested", "wf_validated", "sb_validated", "sh_validated", "approved", "live"):
        gates = check_promotion_gates(report, stage)
        dsr_gate = _find_gate(gates, "min_dsr")
        assert "min_dsr" in dsr_gate.criteria, stage


@pytest.mark.unit
def test_gate_handles_dsr_field_correctly_with_psr_present() -> None:
    """Regression: PSR + DSR coexist without interfering."""
    report = _baseline_report(dsr=0.85, psr=0.85)
    gates = check_promotion_gates(report, "wf_validated")
    psr_gate = _find_gate(gates, "min_psr")
    dsr_gate = _find_gate(gates, "min_dsr")
    assert psr_gate.passed is True
    assert dsr_gate.passed is True
    # Ensure the gate gate_names are distinct and don't conflate values.
    assert psr_gate.actual == {"psr": 0.85}
    assert dsr_gate.actual == {"dsr": 0.85}


@pytest.mark.unit
def test_gate_passes_at_exact_threshold_boundary() -> None:
    """Boundary: dsr == threshold should pass (>=, not >)."""
    report = _baseline_report(dsr=_gate_thresholds("sh_validated")["min_dsr"])
    dsr_gate = _find_gate(check_promotion_gates(report, "sh_validated"), "min_dsr")
    assert dsr_gate.passed is True
