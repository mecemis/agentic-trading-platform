"""Tests for the live-evidence promotion gate (R9, 2026-05-09).

The gate refuses to promote a candidate to ``approved`` or ``live`` on
a backtest report alone. It exists because of the failed mutant
``mean-rev-eth-v1-mut-4396231f`` on 2026-04-29 — that strategy
advanced through every stage on a backtest with Sharpe 0.97, then
collapsed to 3.6% live win rate.

Stages covered by the gate:
  proposed → backtested        — gate inactive (any evidence)
  backtested → wf_validated    — gate inactive
  wf_validated → sb_validated  — gate inactive
  sb_validated → sh_validated  — gate inactive (sandbox is the path here)
  sh_validated → approved      — GATE ACTIVE (requires shadow OR live)
  approved → live              — GATE ACTIVE (requires shadow OR live)
"""

from __future__ import annotations

import pytest
from evaluation_svc.metrics import check_live_evidence_gate

# ---------------------------------------------------------------------------
# Gate inactive for early stages
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "target_stage",
    ["backtested", "wf_validated", "sb_validated", "sh_validated"],
)
@pytest.mark.parametrize(
    "evaluation_type",
    ["backtest", "sandbox", "shadow", "live"],
)
def test_gate_inactive_for_early_stages(target_stage: str, evaluation_type: str) -> None:
    """Stages earlier than ``approved`` accept any evaluation_type. The
    gate only matters when the impact is real money."""
    result = check_live_evidence_gate(
        target_stage=target_stage,
        evaluation_type=evaluation_type,
    )
    assert result.passed is True
    assert result.gate_name == "live_evidence"
    assert result.reason is None


# ---------------------------------------------------------------------------
# Gate active for ``approved`` and ``live``
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize("target_stage", ["approved", "live"])
def test_backtest_evidence_blocks_approved_or_live(target_stage: str) -> None:
    """A backtest report MUST NOT be sufficient to advance to approved/live.

    This is the core invariant. The mean-rev-eth-v1-mut failure happened
    because backtest evidence was treated as sufficient. Without this
    guard, backtests over an arbitrary historical window would dictate
    real-money decisions.
    """
    result = check_live_evidence_gate(
        target_stage=target_stage,
        evaluation_type="backtest",
    )
    assert result.passed is False
    assert result.gate_name == "live_evidence"
    assert result.reason is not None
    assert "backtest" in result.reason
    assert "shadow" in result.reason or "live" in result.reason


@pytest.mark.unit
@pytest.mark.parametrize("target_stage", ["approved", "live"])
def test_sandbox_evidence_blocks_approved_or_live(target_stage: str) -> None:
    """Sandbox (paper-trading) is NOT live evidence either. Paper fills
    are deterministic and don't surface execution-quality issues
    (slippage, partial fills, latency) the way shadow does. Promotion
    to approved requires actual exchange execution evidence."""
    result = check_live_evidence_gate(
        target_stage=target_stage,
        evaluation_type="sandbox",
    )
    assert result.passed is False
    assert "sandbox" in result.reason


@pytest.mark.unit
@pytest.mark.parametrize("target_stage", ["approved", "live"])
def test_shadow_evidence_passes_approved_or_live(target_stage: str) -> None:
    """Shadow execution (real exchange, small/zero size) is the
    minimum live evidence the gate accepts."""
    result = check_live_evidence_gate(
        target_stage=target_stage,
        evaluation_type="shadow",
    )
    assert result.passed is True
    assert result.reason is None


@pytest.mark.unit
@pytest.mark.parametrize("target_stage", ["approved", "live"])
def test_live_evidence_passes_approved_or_live(target_stage: str) -> None:
    """Live execution evidence trivially passes (the strategy is
    already trading real money — the metric gates do the heavy lifting,
    this gate is a no-op for live-sourced reports)."""
    result = check_live_evidence_gate(
        target_stage=target_stage,
        evaluation_type="live",
    )
    assert result.passed is True
    assert result.reason is None


# ---------------------------------------------------------------------------
# Result-shape contract
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_failing_result_includes_actual_evaluation_type() -> None:
    """Operators reading the audit trail need to see WHAT type of
    report was being evaluated when the gate failed."""
    result = check_live_evidence_gate(
        target_stage="approved",
        evaluation_type="backtest",
    )
    assert result.actual["evaluation_type"] == "backtest"
    assert "live" in result.criteria["required_evaluation_type"]
    assert "shadow" in result.criteria["required_evaluation_type"]


@pytest.mark.unit
def test_passing_result_includes_target_stage() -> None:
    result = check_live_evidence_gate(
        target_stage="approved",
        evaluation_type="live",
    )
    assert result.criteria["target_stage"] == "approved"
