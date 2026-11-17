"""API routes for the Promotion Service.

Routes expose the strategy candidate lifecycle as an RBAC-bound REST
surface. Every state transition is audit-logged with the acting
principal so we can reconstruct why a candidate advanced or was
rejected. Candidate identity is (family, name, version) — a second
create call with the same identity is treated as an idempotent replay
and returns the existing candidate unchanged.
"""

from __future__ import annotations

from typing import Any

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
    CandidateLineage,
    StrategyCandidate,
    create_candidate,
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


class AdvanceCandidateRequest(BaseModel):
    """Request to advance a candidate to the next stage."""

    model_config = {"frozen": True}

    target_stage: str = Field(..., min_length=1)


class ApproveCandidateRequest(BaseModel):
    """Request to formally approve a candidate for live trading."""

    model_config = {"frozen": True}

    approval_note: str = Field(..., min_length=1)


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

    def _scope(perm: Permission):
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

        advanced = StrategyCandidate(
            candidate_id=candidate.candidate_id,
            strategy_family=candidate.strategy_family,
            name=candidate.name,
            version=candidate.version,
            parameters=candidate.parameters,
            parameter_bounds=candidate.parameter_bounds,
            symbols=candidate.symbols,
            lineage=candidate.lineage,
            current_stage=target,
            is_active=True,
            rejection_reason=None,
            artifacts=candidate.artifacts,
            approved_by=candidate.approved_by,
            approved_at=candidate.approved_at,
        )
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
        approved_at = get_clock().now().isoformat()
        approved = StrategyCandidate(
            candidate_id=candidate.candidate_id,
            strategy_family=candidate.strategy_family,
            name=candidate.name,
            version=candidate.version,
            parameters=candidate.parameters,
            parameter_bounds=candidate.parameter_bounds,
            symbols=candidate.symbols,
            lineage=candidate.lineage,
            current_stage=PromotionStage.APPROVED,
            is_active=True,
            rejection_reason=None,
            artifacts=candidate.artifacts,
            approved_by=actor,
            approved_at=approved_at,
        )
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
