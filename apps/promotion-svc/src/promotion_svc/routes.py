"""API routes for the Promotion Service.

Routes expose the strategy candidate lifecycle as an RBAC-bound REST
surface. Every state transition is audit-logged with the acting
principal so we can reconstruct why a candidate advanced or was
rejected. Candidate identity is (family, name, version) — a second
create call with the same identity is treated as an idempotent replay
and returns the existing candidate unchanged.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from evaluation_svc.metrics import evaluate_trades, parse_trades
from fastapi import APIRouter, Depends, HTTPException, status
from platform_security import (
    AuthenticatedPrincipal,
    JWTSettings,
    Permission,
    require_scopes,
)
from pydantic import BaseModel, Field

from platform_config import get_clock
from platform_models.enums import PromotionStage
from platform_observability import get_logger
from promotion_svc.candidates import (
    CandidateArtifact,
    CandidateLineage,
    StrategyCandidate,
    advance_candidate,
    create_candidate,
    evaluate_promotion,
    next_stage,
    reject_candidate,
)
from promotion_svc.store import CandidateStore

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------


class CandidateLineagePayload(BaseModel):
    """Lineage block supplied when creating a candidate."""

    model_config = {"frozen": True}

    parent_strategy_id: str | None = None
    parent_candidate_id: str | None = None
    origin: str = Field(..., min_length=1)
    mutation_description: str = Field(..., min_length=1)


class CreateCandidateRequest(BaseModel):
    """Request to create a new strategy candidate."""

    model_config = {"frozen": True}

    strategy_family: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    version: str = Field(..., min_length=1)
    parameters: dict[str, Any]
    parameter_bounds: dict[str, Any] = Field(default_factory=dict)
    symbols: list[str] = Field(..., min_length=1)
    lineage: CandidateLineagePayload


#: Bounds on one request's evidence: years of daily trades, a large sweep.
_MAX_TRADES = 50_000
_MAX_TRIALS = 10_000

#: What each stage's evidence is, recorded on the artifact.
_ARTIFACT_TYPE: dict[str, str] = {
    PromotionStage.BACKTESTED: "backtest",
    PromotionStage.WF_VALIDATED: "walk_forward",
    PromotionStage.SB_VALIDATED: "sandbox",
    PromotionStage.SH_VALIDATED: "shadow",
    PromotionStage.APPROVED: "approval",
}


class EvidencePayload(BaseModel):
    """Closed trades the gates are computed from, on the server.

    ``sr_trials_in_cohort`` holds the Sharpe ratios of the other variants tried
    for this candidate; the deflated Sharpe ratio (DSR) needs them, and without
    them the DSR gate cannot pass.
    """

    model_config = {"frozen": True}

    trades: list[dict[str, Any]] = Field(..., min_length=1, max_length=_MAX_TRADES)
    initial_capital: float = Field(default=100_000.0, gt=0)
    sr_trials_in_cohort: list[float] = Field(default_factory=list, max_length=_MAX_TRIALS)


class AdvanceCandidateRequest(BaseModel):
    """Request to advance a candidate to the next stage, with the evidence for it."""

    model_config = {"frozen": True}

    target_stage: str = Field(..., min_length=1)
    evidence: EvidencePayload


class ApproveCandidateRequest(BaseModel):
    """Request to approve a shadow-validated candidate, with the evidence for it."""

    model_config = {"frozen": True}

    approval_note: str = Field(..., min_length=1)
    evidence: EvidencePayload


class RejectCandidateRequest(BaseModel):
    """Request to reject/retire a candidate."""

    model_config = {"frozen": True}

    reason: str = Field(..., min_length=1)


class CandidateResponse(BaseModel):
    """Serialised view of a strategy candidate."""

    candidate_id: str
    strategy_family: str
    name: str
    version: str
    parameters: dict[str, Any]
    symbols: list[str]
    current_stage: str
    is_active: bool
    rejection_reason: str | None
    approved_by: str | None
    approved_at: str | None
    n_artifacts: int


def _to_response(candidate: StrategyCandidate) -> CandidateResponse:
    return CandidateResponse(
        candidate_id=candidate.candidate_id,
        strategy_family=candidate.strategy_family,
        name=candidate.name,
        version=candidate.version,
        parameters=candidate.parameters,
        symbols=candidate.symbols,
        current_stage=candidate.current_stage,
        is_active=candidate.is_active,
        rejection_reason=candidate.rejection_reason,
        approved_by=candidate.approved_by,
        approved_at=candidate.approved_at,
        n_artifacts=len(candidate.artifacts),
    )


def _gated_transition(
    candidate: StrategyCandidate,
    target: str,
    evidence: EvidencePayload,
    *,
    approved_by: str | None = None,
    metadata: dict[str, Any] | None = None,
    thresholds: Mapping[str, Any] | None = None,
) -> StrategyCandidate:
    """The candidate moved to ``target``, if it is the next stage and the evidence passes its gates.

    ``thresholds`` are the operator's saved values for ``target``, if any.

    Raises:
        HTTPException: 409 for a retired candidate or a stage out of order, 400
            for malformed trades, 422 naming the gates the evidence fails.
    """
    if not candidate.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Candidate is retired")
    expected = next_stage(candidate.current_stage)
    if target != expected:
        detail = (
            f"No stage follows '{candidate.current_stage}'"
            if expected is None
            else f"The next stage from '{candidate.current_stage}' is '{expected}', not '{target}'"
        )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
    try:
        trades = parse_trades(evidence.trades)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid trade data: {e}") from e
    report = evaluate_trades(
        trades,
        initial_capital=evidence.initial_capital,
        sr_trials_in_cohort=list(evidence.sr_trials_in_cohort) or None,
    )
    decision = evaluate_promotion(candidate, report, thresholds)
    if decision.blocking_gates:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "reason": decision.reason,
                "blocking": decision.blocking_gates,
                "failures": [g.reason for g in decision.gate_results if not g.passed and g.reason],
                "gates": [
                    {"gate": g.gate_name, "criteria": g.criteria, "actual": g.actual, "reason": g.reason}
                    for g in decision.gate_results
                    if not g.passed
                ],
            },
        )
    now = get_clock().now().isoformat()
    artifact = CandidateArtifact(
        artifact_id=str(uuid.uuid4()),
        artifact_type=_ARTIFACT_TYPE.get(target, target),
        stage=target,
        evaluation_report=report,
        gate_results=decision.gate_results,
        metadata=dict(metadata or {}),
        created_at=now,
    )
    return advance_candidate(
        candidate,
        decision,
        artifact,
        approved_by=approved_by,
        approved_at=now if approved_by is not None else None,
    )


# ---------------------------------------------------------------------------
# Router factory
# ---------------------------------------------------------------------------


def build_router(
    *,
    store: CandidateStore,
    jwt_settings: JWTSettings,
    auth_required: bool = True,
) -> APIRouter:
    """Build the promotion router with RBAC-bound endpoints.

    Scope map:
        * read list/get      — READ_STRATEGIES
        * create             — PROPOSE_STRATEGY
        * advance (non-LIVE) — PROMOTE_STRATEGY
        * approve (→LIVE)    — APPROVE_STRATEGY
        * reject             — RETIRE_STRATEGY
    """
    router = APIRouter(prefix="/api/v1/promotion", tags=["promotion"])

    def _scope(perm: Permission) -> Any:
        if not auth_required:

            async def _noop() -> None:
                return None

            return Depends(_noop)
        return Depends(require_scopes(perm, settings=jwt_settings))

    read_guard = _scope(Permission.READ_STRATEGIES)
    propose_guard = _scope(Permission.PROPOSE_STRATEGY)
    promote_guard = _scope(Permission.PROMOTE_STRATEGY)
    approve_guard = _scope(Permission.APPROVE_STRATEGY)
    retire_guard = _scope(Permission.RETIRE_STRATEGY)

    def _audit(event: str, principal: AuthenticatedPrincipal | None, **fields: Any) -> None:
        logger.info(
            event,
            actor=principal.subject if principal else "anonymous",
            **fields,
        )

    # -- Read ---------------------------------------------------------------

    @router.get("/candidates", response_model=list[CandidateResponse])
    async def list_candidates(
        _principal: AuthenticatedPrincipal | None = read_guard,
    ) -> list[CandidateResponse]:
        return [_to_response(c) for c in await store.list_all()]

    @router.get("/candidates/{candidate_id}", response_model=CandidateResponse)
    async def get_candidate(
        candidate_id: str,
        _principal: AuthenticatedPrincipal | None = read_guard,
    ) -> CandidateResponse:
        candidate = await store.get(candidate_id)
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Candidate {candidate_id} not found",
            )
        return _to_response(candidate)

    # -- Create (idempotent by identity) ------------------------------------

    @router.post(
        "/candidates",
        response_model=CandidateResponse,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_candidate_endpoint(
        request: CreateCandidateRequest,
        principal: AuthenticatedPrincipal | None = propose_guard,
    ) -> CandidateResponse:
        # Idempotency: identity is (family, name, version). A replay
        # with the same identity must not produce duplicate candidates.
        # Use get_by_identity so the DB-backed store can serve this as a
        # single indexed SELECT instead of scanning every row.
        existing = await store.get_by_identity(request.strategy_family, request.name, request.version)
        if existing is not None:
            _audit(
                "promotion_create_replay",
                principal,
                candidate_id=existing.candidate_id,
                family=request.strategy_family,
                name=request.name,
                version=request.version,
            )
            return _to_response(existing)

        lineage = CandidateLineage(
            parent_strategy_id=request.lineage.parent_strategy_id,
            parent_candidate_id=request.lineage.parent_candidate_id,
            origin=request.lineage.origin,
            mutation_description=request.lineage.mutation_description,
        )
        candidate = create_candidate(
            strategy_family=request.strategy_family,
            name=request.name,
            version=request.version,
            parameters=request.parameters,
            symbols=request.symbols,
            lineage=lineage,
            parameter_bounds=request.parameter_bounds,
        )
        await store.save(candidate)

        _audit(
            "promotion_candidate_created",
            principal,
            candidate_id=candidate.candidate_id,
            family=candidate.strategy_family,
            name=candidate.name,
            version=candidate.version,
            origin=lineage.origin,
        )
        return _to_response(candidate)

    # -- Advance (non-terminal transitions) ---------------------------------

    @router.post("/candidates/{candidate_id}/advance", response_model=CandidateResponse)
    async def advance_candidate_endpoint(
        candidate_id: str,
        request: AdvanceCandidateRequest,
        principal: AuthenticatedPrincipal | None = promote_guard,
    ) -> CandidateResponse:
        candidate = await store.get(candidate_id)
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Candidate {candidate_id} not found",
            )

        target = request.target_stage
        if target in {PromotionStage.APPROVED, PromotionStage.LIVE}:
            # Terminal transitions demand APPROVE_STRATEGY — forcing
            # callers to hit the dedicated /approve endpoint prevents
            # scope laundering via a generic "advance" call.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Use /approve for APPROVED/LIVE transitions",
            )

        advanced = _gated_transition(candidate, target, request.evidence)
        await store.save(advanced)

        _audit(
            "promotion_candidate_advanced",
            principal,
            candidate_id=candidate_id,
            from_stage=candidate.current_stage,
            to_stage=target,
        )
        return _to_response(advanced)

    # -- Approve (APPROVED / LIVE) ------------------------------------------

    @router.post("/candidates/{candidate_id}/approve", response_model=CandidateResponse)
    async def approve_candidate_endpoint(
        candidate_id: str,
        request: ApproveCandidateRequest,
        principal: AuthenticatedPrincipal | None = approve_guard,
    ) -> CandidateResponse:
        candidate = await store.get(candidate_id)
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Candidate {candidate_id} not found",
            )

        actor = principal.subject if principal else "system"
        approved = _gated_transition(candidate, PromotionStage.APPROVED, request.evidence, approved_by=actor)
        approved_at = approved.approved_at
        await store.save(approved)

        _audit(
            "promotion_candidate_approved",
            principal,
            candidate_id=candidate_id,
            approval_note=request.approval_note,
            approved_at=approved_at,
        )
        return _to_response(approved)

    # -- Reject -------------------------------------------------------------

    @router.post("/candidates/{candidate_id}/reject", response_model=CandidateResponse)
    async def reject_candidate_endpoint(
        candidate_id: str,
        request: RejectCandidateRequest,
        principal: AuthenticatedPrincipal | None = retire_guard,
    ) -> CandidateResponse:
        candidate = await store.get(candidate_id)
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Candidate {candidate_id} not found",
            )

        retired = reject_candidate(candidate, request.reason)
        await store.save(retired)

        _audit(
            "promotion_candidate_rejected",
            principal,
            candidate_id=candidate_id,
            reason=request.reason,
        )
        return _to_response(retired)

    return router
