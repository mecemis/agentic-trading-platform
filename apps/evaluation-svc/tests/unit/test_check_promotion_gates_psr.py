"""Unit tests for the min_psr promotion gate added to check_promotion_gates."""

from __future__ import annotations

import pytest
from evaluation_svc.metrics import EvaluationReport, GateResult, check_promotion_gates


def _baseline_report(*, psr: float | None) -> EvaluationReport:
    """A report sized to pass non-PSR gates so we can isolate the PSR gate."""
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
    )


def _find_gate(gates: list[GateResult], name: str) -> GateResult:
    for g in gates:
        if g.gate_name == name:
            return g
    raise AssertionError(f"gate {name!r} not present in {[g.gate_name for g in gates]}")


@pytest.mark.unit
def test_min_psr_gate_passes_when_psr_meets_threshold() -> None:
    # backtested gate threshold for min_psr is 0.60.
    report = _baseline_report(psr=0.65)
    gates = check_promotion_gates(report, "backtested")
    psr_gate = _find_gate(gates, "min_psr")
    assert psr_gate.passed is True
    assert psr_gate.criteria == {"min_psr": 0.60}
    assert psr_gate.actual == {"psr": 0.65}
    assert psr_gate.reason is None


@pytest.mark.unit
def test_min_psr_gate_fails_when_psr_below_threshold() -> None:
    # sh_validated gate threshold for min_psr is 0.95.
    report = _baseline_report(psr=0.80)
    gates = check_promotion_gates(report, "sh_validated")
    psr_gate = _find_gate(gates, "min_psr")
    assert psr_gate.passed is False
    assert psr_gate.criteria == {"min_psr": 0.95}
    assert psr_gate.actual == {"psr": 0.80}
    assert psr_gate.reason is not None and "0.95" in psr_gate.reason


@pytest.mark.unit
def test_min_psr_gate_fails_when_psr_is_none() -> None:
    # Fail-closed: degenerate computation cannot satisfy the gate.
    report = _baseline_report(psr=None)
    gates = check_promotion_gates(report, "backtested")
    psr_gate = _find_gate(gates, "min_psr")
    assert psr_gate.passed is False
    assert psr_gate.actual == {"psr": None}
    assert psr_gate.reason is not None


@pytest.mark.unit
def test_min_psr_thresholds_increase_across_stages() -> None:
    """Thresholds tighten as stages advance toward LIVE.

    backtested(0.60) < wf_validated(0.75) < sb_validated(0.85) < sh_validated(0.95).
    """
    report = _baseline_report(psr=0.50)
    expected = [
        ("backtested", 0.60),
        ("wf_validated", 0.75),
        ("sb_validated", 0.85),
        ("sh_validated", 0.95),
        ("approved", 0.95),
        ("live", 0.95),
    ]
    seen = []
    for stage, threshold in expected:
        psr_gate = _find_gate(check_promotion_gates(report, stage), "min_psr")
        assert psr_gate.criteria == {"min_psr": threshold}, stage
        seen.append(threshold)
    # Monotonic non-decreasing.
    assert seen == sorted(seen)


@pytest.mark.unit
def test_min_psr_gate_passes_at_exact_threshold_boundary() -> None:
    """Boundary check: psr == threshold should pass (>=, not >)."""
    report = _baseline_report(psr=0.95)
    psr_gate = _find_gate(check_promotion_gates(report, "sh_validated"), "min_psr")
    assert psr_gate.passed is True
