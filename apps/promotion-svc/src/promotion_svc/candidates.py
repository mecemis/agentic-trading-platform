"""Strategy candidate models and promotion pipeline logic.

A candidate is a versioned proposal for a strategy change — new strategy,
parameter tweak, or variant. Candidates flow through the promotion pipeline:

    PROPOSED → BACKTESTED → WF_VALIDATED → SB_VALIDATED → SH_VALIDATED → APPROVED → LIVE

Each stage requires evaluation artifacts to pass gate criteria.
Candidates are immutable proposals; the pipeline tracks their lifecycle.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from evaluation_svc.metrics import (
    EvaluationReport,
    GateResult,
    check_promotion_gates,
)

from platform_models.enums import PromotionStage

# ---------------------------------------------------------------------------
# Candidate artifact
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CandidateArtifact:
    """Evaluation artifact attached to a candidate at a specific stage.

    Each artifact captures the evaluation evidence that supports (or blocks)
    advancement through the promotion pipeline.
    """

    artifact_id: str
    artifact_type: str  # backtest, walk_forward, sandbox, shadow
    stage: str  # stage this artifact was produced for
    evaluation_report: EvaluationReport
    gate_results: list[GateResult]
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""  # ISO timestamp


@dataclass(frozen=True)
class CandidateLineage:
    """Lineage information tracking where a candidate came from."""

    parent_strategy_id: str | None  # existing strategy being evolved
    parent_candidate_id: str | None  # previous candidate in the chain
    origin: str  # "manual", "learning_agent", "parameter_sweep"
    mutation_description: str  # what changed vs parent


# ---------------------------------------------------------------------------
# Strategy candidate
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StrategyCandidate:
    """A versioned strategy proposal flowing through the promotion pipeline.

    Candidates are immutable snapshots: once created, their parameters don't
    change. Promotion advances the stage; rejection retires them.
    """

    candidate_id: str
    strategy_family: str
    name: str
    version: str  # semantic version
    parameters: dict[str, Any]
    parameter_bounds: dict[str, Any]
    symbols: list[str]
    lineage: CandidateLineage

    # Lifecycle
    current_stage: str = PromotionStage.PROPOSED
    is_active: bool = True
    rejection_reason: str | None = None

    # Evaluation artifacts collected per stage
    artifacts: list[CandidateArtifact] = field(default_factory=list)

    # Approval tracking
    approved_by: str | None = None
    approved_at: str | None = None


# ---------------------------------------------------------------------------
# Promotion pipeline logic (pure functions)
# ---------------------------------------------------------------------------


#: Stages of the earlier, longer path. Kept for the history they record; a
#: candidate still at one moves next to approved.
LEGACY_STAGES: frozenset[str] = frozenset(
    {
        PromotionStage.WALK_FORWARD,
        PromotionStage.WF_VALIDATED,
        PromotionStage.SANDBOX,
        PromotionStage.SB_VALIDATED,
        PromotionStage.SHADOW,
        PromotionStage.SH_VALIDATED,
    }
)

# Legal forward transitions: two steps to paper trading.
_FORWARD_TRANSITIONS: dict[str, str] = {
    PromotionStage.PROPOSED: PromotionStage.BACKTESTED,
    PromotionStage.BACKTESTED: PromotionStage.APPROVED,
    **dict.fromkeys(LEGACY_STAGES, PromotionStage.APPROVED),
    PromotionStage.APPROVED: PromotionStage.LIVE,
}


def next_stage(stage: str) -> str | None:
    """The one stage a candidate at ``stage`` may move to, or None at the end."""
    return _FORWARD_TRANSITIONS.get(stage)


# Stages that require human approval before advancing
_APPROVAL_REQUIRED_STAGES: frozenset[str] = frozenset(
    {
        PromotionStage.APPROVED,
        PromotionStage.LIVE,
    }
)


@dataclass(frozen=True)
class PromotionDecision:
    """Result of attempting to advance a candidate."""

    candidate_id: str
    from_stage: str
    target_stage: str
    approved: bool
    gate_results: list[GateResult]
    blocking_gates: list[str]
    requires_human_approval: bool
    reason: str


def evaluate_promotion(
    candidate: StrategyCandidate,
    evaluation: EvaluationReport,
    thresholds: Mapping[str, Any] | None = None,
) -> PromotionDecision:
    """Evaluate whether a candidate should advance to the next stage.

    Runs gate checks for the target stage. If all gates pass and no human
    approval is required, the candidate is approved to advance.
    """
    current = candidate.current_stage
    target = _FORWARD_TRANSITIONS.get(current)

    if target is None:
        return PromotionDecision(
            candidate_id=candidate.candidate_id,
            from_stage=current,
            target_stage="",
            approved=False,
            gate_results=[],
            blocking_gates=[],
            requires_human_approval=False,
            reason=f"No forward transition from stage '{current}'",
        )

    gates = check_promotion_gates(evaluation, target, thresholds)
    blocking = [g.gate_name for g in gates if not g.passed]
    all_passed = len(blocking) == 0
    needs_approval = target in _APPROVAL_REQUIRED_STAGES

    if not all_passed:
        reason = f"Failed gates: {', '.join(blocking)}"
        approved = False
    elif needs_approval:
        reason = f"Gates passed; awaiting human approval for {target}"
        approved = False
    else:
        reason = f"All gates passed for {target}"
        approved = True

    return PromotionDecision(
        candidate_id=candidate.candidate_id,
        from_stage=current,
        target_stage=target,
        approved=approved,
        gate_results=gates,
        blocking_gates=blocking,
        requires_human_approval=needs_approval and all_passed,
        reason=reason,
    )


def advance_candidate(
    candidate: StrategyCandidate,
    decision: PromotionDecision,
    artifact: CandidateArtifact,
    approved_by: str | None = None,
    approved_at: str | None = None,
) -> StrategyCandidate:
    """Create a new candidate snapshot advanced to the next stage.

    Returns a new frozen StrategyCandidate with the updated stage and
    artifact attached. The original candidate is never mutated.
    """
    if not decision.approved and not (decision.requires_human_approval and approved_by is not None):
        raise ValueError(f"Cannot advance: {decision.reason}")

    return StrategyCandidate(
        candidate_id=candidate.candidate_id,
        strategy_family=candidate.strategy_family,
        name=candidate.name,
        version=candidate.version,
        parameters=candidate.parameters,
        parameter_bounds=candidate.parameter_bounds,
        symbols=candidate.symbols,
        lineage=candidate.lineage,
        current_stage=decision.target_stage,
        is_active=True,
        rejection_reason=None,
        artifacts=[*candidate.artifacts, artifact],
        approved_by=approved_by or candidate.approved_by,
        approved_at=approved_at or candidate.approved_at,
    )


def reject_candidate(
    candidate: StrategyCandidate,
    reason: str,
) -> StrategyCandidate:
    """Create a new candidate snapshot marked as rejected/retired."""
    return StrategyCandidate(
        candidate_id=candidate.candidate_id,
        strategy_family=candidate.strategy_family,
        name=candidate.name,
        version=candidate.version,
        parameters=candidate.parameters,
        parameter_bounds=candidate.parameter_bounds,
        symbols=candidate.symbols,
        lineage=candidate.lineage,
        current_stage=PromotionStage.RETIRED,
        is_active=False,
        rejection_reason=reason,
        artifacts=candidate.artifacts,
        approved_by=candidate.approved_by,
        approved_at=candidate.approved_at,
    )


def create_candidate(
    strategy_family: str,
    name: str,
    version: str,
    parameters: dict[str, Any],
    symbols: list[str],
    lineage: CandidateLineage,
    parameter_bounds: dict[str, Any] | None = None,
) -> StrategyCandidate:
    """Factory for creating a new strategy candidate in PROPOSED stage."""
    return StrategyCandidate(
        candidate_id=str(uuid.uuid4()),
        strategy_family=strategy_family,
        name=name,
        version=version,
        parameters=parameters,
        parameter_bounds=parameter_bounds or {},
        symbols=symbols,
        lineage=lineage,
    )
