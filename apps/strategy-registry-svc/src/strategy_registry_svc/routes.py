"""FastAPI routes for strategy registry."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from platform_security import AuthenticatedPrincipal, JWTSettings, Permission, require_scopes
from sqlalchemy import select

from platform_config import get_session
from platform_observability import get_logger
from strategy_registry_svc.models import StrategyFamilyDefaults
from strategy_registry_svc.schemas import (
    PromoteRequest,
    PromotionResponse,
    StrategyCreate,
    StrategyListResponse,
    StrategyResponse,
    StrategyUpdate,
)
from strategy_registry_svc.service import (
    BucketCapExceededError,
    InvalidStageTransitionError,
    StrategyAlreadyExistsError,
    StrategyDefinitionFrozenError,
    StrategyNotFoundError,
    StrategyRegistryService,
)

logger = get_logger(__name__)

#: Reads, unauthenticated (private network). Writes are in ``build_write_router``.
router = APIRouter(prefix="/api/v1/strategies", tags=["strategies"])


@router.get("/", response_model=StrategyListResponse)
async def list_strategies(
    family: str | None = Query(default=None, description="Filter by strategy family"),
    stage: str | None = Query(default=None, description="Filter by promotion stage"),
    symbol: str | None = Query(default=None, description="Filter by traded symbol"),
    is_active: bool | None = Query(default=None, description="Filter by active status"),
    page: int = Query(default=1, ge=1, description="Page number"),
    limit: int = Query(default=50, ge=1, le=200, description="Items per page"),
) -> StrategyListResponse:
    """List strategies with optional filters and pagination."""
    async with get_session() as session:
        svc = StrategyRegistryService(session)
        strategies, total = await svc.list_strategies(
            family=family,
            stage=stage,
            symbol=symbol,
            is_active=is_active,
            page=page,
            limit=limit,
        )
        return StrategyListResponse(
            items=[StrategyResponse.model_validate(s) for s in strategies],
            total=total,
            page=page,
            limit=limit,
        )


@router.get("/approved", response_model=list[StrategyResponse])
async def get_approved_strategies(
    symbol: str | None = Query(default=None, description="Filter by traded symbol"),
    regime: str | None = Query(default=None, description="Filter by regime compatibility"),
) -> list[StrategyResponse]:
    """Get strategies approved for trading, optionally filtered by symbol and regime."""
    async with get_session() as session:
        svc = StrategyRegistryService(session)
        strategies = await svc.get_approved_strategies(symbol=symbol, regime=regime)
        return [StrategyResponse.model_validate(s) for s in strategies]


@router.get("/{strategy_id}", response_model=StrategyResponse)
async def get_strategy(strategy_id: str) -> StrategyResponse:
    """Get a single strategy by its human-readable ID."""
    async with get_session() as session:
        svc = StrategyRegistryService(session)
        try:
            strategy = await svc.get_strategy(strategy_id)
        except StrategyNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return StrategyResponse.model_validate(strategy)


@router.get("/{strategy_id}/history", response_model=list[PromotionResponse])
async def get_promotion_history(strategy_id: str) -> list[PromotionResponse]:
    """Get the full promotion history for a strategy."""
    async with get_session() as session:
        svc = StrategyRegistryService(session)
        try:
            records = await svc.get_promotion_history(strategy_id)
        except StrategyNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return [PromotionResponse.model_validate(r) for r in records]


family_defaults_router = APIRouter(prefix="/api/v1/families/defaults", tags=["family-defaults"])


@family_defaults_router.get("/{family}")
async def get_family_defaults(family: str) -> dict[str, Any]:
    """Return per-family exit-method defaults.

    Resolution order:
      1. Exact match in ``strategies.strategy_family_defaults``
      2. Fuzzy substring match (e.g. "tsmom_btc" matches "tsmom") — excludes _global_default
      3. ``_global_default`` row (the failsafe; conservative settings)

    Future-promoted strategies in unknown families still get a safe config via (3)
    without manual operator action.
    """
    async with get_session() as session:
        # 1. Exact
        result = await session.execute(select(StrategyFamilyDefaults).where(StrategyFamilyDefaults.family == family))
        row = result.scalar_one_or_none()

        # 2. Fuzzy — substring either direction (e.g. "tsmom_v2" contains "tsmom")
        if row is None:
            fuzzy = await session.execute(
                select(StrategyFamilyDefaults).where(StrategyFamilyDefaults.family != "_global_default")
            )
            for candidate in fuzzy.scalars():
                if candidate.family in family or family in candidate.family:
                    row = candidate
                    break

        # 3. Global default failsafe
        if row is None:
            global_result = await session.execute(
                select(StrategyFamilyDefaults).where(StrategyFamilyDefaults.family == "_global_default")
            )
            row = global_result.scalar_one()

        return {
            "family": row.family,
            "exit_method": row.exit_method,
            "trail_atr_mult": float(row.trail_atr_mult) if row.trail_atr_mult is not None else None,
            "leverage_class_mod": float(row.leverage_class_mod),
            "time_stop_bars": row.time_stop_bars,
            "notes": row.notes,
        }


def build_write_router(*, jwt_settings: JWTSettings, auth_required: bool = True) -> APIRouter:
    """The routes that change strategies, each behind its scope.

    * create, update — PROPOSE_STRATEGY (analyst and up)
    * promote        — RECORD_STAGE (promotion-svc only, once the gates pass; this checks only the order)
    * retire         — RETIRE_STRATEGY (operator, and the gateway for the dashboard)

    Reads stay on the module-level ``router`` without auth, as before: the
    service is reached on the private network only, and other services read it.
    """
    router = APIRouter(prefix="/api/v1/strategies", tags=["strategies"])

    def _scope(perm: Permission) -> Any:
        if not auth_required:

            async def _noop() -> None:
                return None

            return Depends(_noop)
        return Depends(require_scopes(perm, settings=jwt_settings))

    propose_guard = _scope(Permission.PROPOSE_STRATEGY)
    promote_guard = _scope(Permission.RECORD_STAGE)
    retire_guard = _scope(Permission.RETIRE_STRATEGY)

    @router.post("/", response_model=StrategyResponse, status_code=201)
    async def create_strategy(
        body: StrategyCreate, _principal: AuthenticatedPrincipal | None = propose_guard
    ) -> StrategyResponse:
        """Create a new strategy definition."""
        async with get_session() as session:
            svc = StrategyRegistryService(session)
            try:
                strategy = await svc.create_strategy(body)
            except StrategyAlreadyExistsError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except BucketCapExceededError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return StrategyResponse.model_validate(strategy)

    @router.patch("/{strategy_id}", response_model=StrategyResponse)
    async def update_strategy(
        strategy_id: str, body: StrategyUpdate, _principal: AuthenticatedPrincipal | None = propose_guard
    ) -> StrategyResponse:
        """Partially update a strategy definition."""
        async with get_session() as session:
            svc = StrategyRegistryService(session)
            try:
                strategy = await svc.update_strategy(strategy_id, body)
            except StrategyNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except StrategyDefinitionFrozenError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except BucketCapExceededError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return StrategyResponse.model_validate(strategy)

    @router.post("/{strategy_id}/promote", response_model=PromotionResponse, status_code=201)
    async def promote_strategy(
        strategy_id: str, body: PromoteRequest, _principal: AuthenticatedPrincipal | None = promote_guard
    ) -> PromotionResponse:
        """Promote a strategy to the next lifecycle stage."""
        async with get_session() as session:
            svc = StrategyRegistryService(session)
            try:
                record = await svc.promote_strategy(
                    strategy_id,
                    body.target_stage,
                    body.promoted_by,
                    gate_checks=body.gate_checks,
                    evaluation_summary=body.evaluation_summary,
                    notes=body.notes,
                )
            except StrategyNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except InvalidStageTransitionError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return PromotionResponse.model_validate(record)

    @router.post("/{strategy_id}/retire", response_model=StrategyResponse)
    async def retire_strategy(
        strategy_id: str, _principal: AuthenticatedPrincipal | None = retire_guard
    ) -> StrategyResponse:
        """Retire a strategy, removing it from active trading."""
        async with get_session() as session:
            svc = StrategyRegistryService(session)
            try:
                strategy = await svc.retire_strategy(strategy_id)
            except StrategyNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return StrategyResponse.model_validate(strategy)

    return router
