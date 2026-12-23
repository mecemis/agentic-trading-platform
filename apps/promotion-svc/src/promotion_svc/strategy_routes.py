"""Advancing a registry strategy on a backtest run that promotion-svc reads itself.

The caller names a strategy and a completed backtest run. promotion-svc
fetches the run's trades from backtest-engine, checks the run is this
strategy as the registry defines it, computes the deflated Sharpe ratio
against the other runs tried for the family, runs the next stage's gates and,
only if they pass, records the stage in its own store and then in the
registry. Approval is a separate call under its own scope.

Two steps reach paper trading: ``backtested`` on one run, then ``approved``
on another, each judged on a backtest run under the gates saved for that
step (the defaults otherwise).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, status
from platform_security import AuthenticatedPrincipal, JWTSettings, Permission, require_scopes
from pydantic import BaseModel, Field, ValidationError

from platform_config import get_clock
from platform_models.enums import PromotionStage
from platform_observability import get_logger
from promotion_svc.candidates import (
    CandidateLineage,
    StrategyCandidate,
    create_candidate,
    gates_skipped,
    next_stage,
    skip_to_approved,
)
from promotion_svc.clients import Backtests, EvidenceNotReadyError, Registry, UpstreamError
from promotion_svc.evidence import StageOutOfSyncError, evidence_problems, period_sharpe, registry_steps
from promotion_svc.gate_settings import GateSettingsStore, effective_thresholds
from promotion_svc.routes import EvidencePayload, _gated_transition
from promotion_svc.store import CandidateStore

logger = get_logger(__name__)

#: Most runs of the family used for the DSR cohort, the evidence run included.
MAX_COHORT = 30
_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
StrategyId = Path(..., pattern=_ID_PATTERN)


class AdvanceRequest(BaseModel):
    """The run to judge the next stage on, and who asked."""

    model_config = {"frozen": True, "extra": "forbid"}

    job_id: str = Field(..., pattern=_ID_PATTERN)
    operator: str | None = Field(default=None, min_length=1, max_length=64)


class ApproveRequest(AdvanceRequest):
    note: str = Field(..., min_length=1, max_length=500)


class SkipGatesRequest(BaseModel):
    """Start a strategy on paper without the gates: who asked, and why if they said."""

    model_config = {"frozen": True, "extra": "forbid"}

    operator: str | None = Field(default=None, min_length=1, max_length=64)
    note: str | None = Field(default=None, max_length=500)


def _version(strategy: dict[str, Any]) -> str:
    return f"{strategy.get('version_major', 1)}.{strategy.get('version_minor', 0)}.{strategy.get('version_patch', 0)}"


def _evidence(candidate: StrategyCandidate | None) -> list[dict[str, Any]]:
    if candidate is None:
        return []
    return [
        {
            "stage": a.stage,
            "job_id": a.metadata.get("job_id"),
            "created_at": a.created_at,
            "dsr_cohort": a.metadata.get("dsr_cohort"),
            "gates_skipped": bool(a.metadata.get("gates_skipped")),
            "gates": [{"gate": g.gate_name, "passed": g.passed, "reason": g.reason} for g in a.gate_results],
        }
        for a in candidate.artifacts
    ]


def _state(strategy: dict[str, Any], candidate: StrategyCandidate | None) -> dict[str, Any]:
    stage = candidate.current_stage if candidate else PromotionStage.PROPOSED
    upcoming: str | None = next_stage(stage)
    if strategy["current_stage"] == PromotionStage.RETIRED:
        # Retired in the registry ends the path, whatever stage it had reached.
        stage, upcoming = PromotionStage.RETIRED, None
    return {
        "strategy_id": strategy["strategy_id"],
        "family": strategy["family"],
        "stage": stage,
        "registry_stage": strategy["current_stage"],
        "in_sync": strategy["current_stage"] == stage,
        # Paper only: nothing past approved is reachable from here.
        "next_stage": upcoming if upcoming not in (PromotionStage.LIVE, None) else None,
        "needs_approval": upcoming == PromotionStage.APPROVED,
        "candidate_id": candidate.candidate_id if candidate else None,
        "approved_by": candidate.approved_by if candidate else None,
        "approved_at": candidate.approved_at if candidate else None,
        "gates_skipped": gates_skipped(candidate),
        "evidence": _evidence(candidate),
    }


def _upstream(e: UpstreamError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))


class StrategyPromotion:
    """The steps of one advance, over the store, the registry and backtest-engine."""

    def __init__(
        self, store: CandidateStore, registry: Registry, backtests: Backtests, gates: GateSettingsStore
    ) -> None:
        self._store = store
        self._registry = registry
        self._backtests = backtests
        self._gates = gates

    async def thresholds(self, stage: str) -> Mapping[str, Any]:
        """The operator's saved gates for ``stage``, read on every advance."""
        return await effective_thresholds(self._gates, stage)

    async def strategy(self, strategy_id: str) -> dict[str, Any]:
        try:
            strategy = await self._registry.get_strategy(strategy_id)
        except UpstreamError as e:
            raise _upstream(e) from e
        if strategy is None:
            raise HTTPException(status_code=404, detail=f"Strategy {strategy_id} not found")
        return strategy

    async def candidate(self, strategy: dict[str, Any]) -> StrategyCandidate | None:
        return await self._store.get_by_identity(strategy["family"], strategy["strategy_id"], _version(strategy))

    async def candidate_or_new(self, strategy: dict[str, Any]) -> StrategyCandidate:
        """The stored candidate, or a new unsaved one: it is stored only once a stage passes."""
        existing = await self.candidate(strategy)
        if existing is not None:
            return existing
        candidate = create_candidate(
            strategy_family=strategy["family"],
            name=strategy["strategy_id"],
            version=_version(strategy),
            parameters=dict(strategy.get("parameters") or {}),
            symbols=list(strategy.get("symbols") or []),
            parameter_bounds=dict(strategy.get("parameter_bounds") or {}),
            lineage=CandidateLineage(
                parent_strategy_id=strategy["strategy_id"],
                parent_candidate_id=None,
                origin="registry",
                mutation_description="registry strategy as defined",
            ),
        )
        return candidate

    async def sync_registry(
        self, strategy: dict[str, Any], stage: str, *, by: str, summary: dict[str, Any] | None = None
    ) -> None:
        """Record in the registry every stage it lacks up to ``stage``."""
        try:
            steps = registry_steps(strategy["current_stage"], stage)
        except StageOutOfSyncError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        gate_checks = (summary or {}).get("gates", {})
        notes = (
            f"recorded by promotion-svc on backtest run {summary['job_id']}"
            if summary
            else "recorded by promotion-svc: catching up a stage it had already recorded"
        )
        for step in steps:
            try:
                await self._registry.record_stage(
                    strategy["strategy_id"],
                    step,
                    promoted_by=by,
                    notes=notes,
                    gate_checks=gate_checks,
                    evaluation_summary=summary or {},
                )
            except UpstreamError as e:
                raise HTTPException(
                    status_code=502,
                    detail=f"promotion-svc has the strategy at '{stage}' but the registry write failed ({e}); "
                    "the next advance records it",
                ) from e
            strategy["current_stage"] = step

    async def record_skip(self, strategy: dict[str, Any], *, by: str, note: str | None) -> None:
        """Record approved in the registry, saying the gates were skipped and by whom."""
        notes = f"started on paper without the gates by {by}" + (f": {note}" if note else "")
        try:
            await self._registry.record_stage(
                strategy["strategy_id"],
                PromotionStage.APPROVED,
                promoted_by=by,
                notes=notes,
                gate_checks={"gates_skipped": True},
                evaluation_summary={"gates_skipped": True},
            )
        except UpstreamError as e:
            raise HTTPException(
                status_code=502,
                detail=f"promotion-svc has the strategy at 'approved' but the registry write failed ({e}); "
                "the next call records it",
            ) from e
        strategy["current_stage"] = PromotionStage.APPROVED

    async def skipped(self) -> list[str]:
        """Strategy ids whose approval skipped the gates."""
        return sorted(c.name for c in await self._store.list_all() if c.is_active and gates_skipped(c))

    async def save(self, candidate: StrategyCandidate) -> None:
        await self._store.save(candidate)

    async def run(self, job_id: str) -> dict[str, Any]:
        try:
            run = await self._backtests.get_result(job_id)
        except EvidenceNotReadyError as e:
            raise HTTPException(status_code=409, detail=f"run {job_id} has no result yet ({e})") from e
        except UpstreamError as e:
            raise _upstream(e) from e
        if run is None:
            raise HTTPException(status_code=404, detail=f"Backtest run {job_id} not found")
        return run

    async def cohort(self, family: str, job_id: str, trades: list[dict[str, Any]], capital: float) -> list[float]:
        """Per-period Sharpe of the evidence run and the other runs tried for its family."""
        try:
            others = [r for r in await self._backtests.family_runs(family) if r.get("job_id") != job_id]
        except UpstreamError as e:
            raise _upstream(e) from e
        results = await asyncio.gather(
            *(self._backtests.get_result(str(r["job_id"])) for r in others[: MAX_COHORT - 1]),
            return_exceptions=True,
        )
        sharpes = [period_sharpe(trades, initial_capital=capital)]
        for res in results:
            if isinstance(res, dict):
                job = res.get("job") or {}
                sharpes.append(
                    period_sharpe(
                        (res.get("result") or {}).get("trades") or [],
                        initial_capital=float(job.get("initial_capital") or capital),
                    )
                )
        return [s for s in sharpes if s is not None]


async def _advance(
    flow: StrategyPromotion,
    strategy_id: str,
    request: AdvanceRequest,
    principal: AuthenticatedPrincipal | None,
    *,
    approving: bool,
) -> dict[str, Any]:
    by = request.operator or (principal.subject if principal else "system")
    strategy = await flow.strategy(strategy_id)
    candidate = await flow.candidate_or_new(strategy)
    await flow.sync_registry(strategy, candidate.current_stage, by=by)

    target = next_stage(candidate.current_stage)
    if target is None or target == PromotionStage.LIVE:
        raise HTTPException(status_code=409, detail=f"No stage follows '{candidate.current_stage}' on paper")
    if approving != (target == PromotionStage.APPROVED):
        hint = "use /approve: the next stage is approved" if not approving else f"the next stage is '{target}'"
        raise HTTPException(status_code=409, detail=hint)

    run = await flow.run(request.job_id)
    job, trades = run.get("job") or {}, (run.get("result") or {}).get("trades") or []
    used = {str(a.metadata.get("job_id")) for a in candidate.artifacts if a.metadata.get("job_id")}
    problems = evidence_problems(strategy, job, trades, used_job_ids=used)
    if problems:
        raise HTTPException(status_code=422, detail={"reason": "Not evidence for this strategy", "problems": problems})

    capital = float(job.get("initial_capital") or 100_000.0)
    cohort = await flow.cohort(strategy["family"], request.job_id, trades, capital)
    try:
        evidence = EvidencePayload(trades=trades, initial_capital=capital, sr_trials_in_cohort=cohort)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail={"reason": "Run too large to judge", "problems": [str(e)]}) from e
    advanced = _gated_transition(
        candidate,
        target,
        evidence,
        approved_by=by if approving else None,
        metadata={"job_id": request.job_id, "dsr_cohort": len(cohort), "requested_by": by},
        thresholds=await flow.thresholds(target),
    )
    await flow.save(advanced)
    report = advanced.artifacts[-1].evaluation_report
    assert report is not None  # a gated transition always carries its report
    summary = {
        "job_id": request.job_id,
        "gates": {g.gate_name: g.passed for g in advanced.artifacts[-1].gate_results},
        "trades": report.total_trades,
        "net_pnl": report.net_pnl,
        "sharpe": report.sharpe_ratio,
        "dsr": report.dsr,
    }
    logger.info(
        "promotion_strategy_advanced",
        strategy_id=strategy_id,
        to_stage=target,
        job_id=request.job_id,
        actor=principal.subject if principal else "anonymous",
        operator=by,
    )
    await flow.sync_registry(strategy, target, by=by, summary=summary)
    return _state(strategy, advanced)


async def _skip_gates(
    flow: StrategyPromotion,
    strategy_id: str,
    request: SkipGatesRequest,
    principal: AuthenticatedPrincipal | None,
) -> dict[str, Any]:
    by = request.operator or (principal.subject if principal else "system")
    strategy = await flow.strategy(strategy_id)
    candidate = await flow.candidate_or_new(strategy)
    await flow.sync_registry(strategy, candidate.current_stage, by=by)
    try:
        skipped = skip_to_approved(
            candidate, by=by, note=request.note, now=get_clock().now().isoformat(), artifact_id=str(uuid.uuid4())
        )
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    await flow.save(skipped)
    logger.info(
        "promotion_strategy_gates_skipped",
        strategy_id=strategy_id,
        from_stage=candidate.current_stage,
        actor=principal.subject if principal else "anonymous",
        operator=by,
    )
    await flow.record_skip(strategy, by=by, note=request.note)
    return _state(strategy, skipped)


def build_strategy_router(
    *,
    store: CandidateStore,
    registry: Registry,
    backtests: Backtests,
    gates: GateSettingsStore,
    jwt_settings: JWTSettings,
    auth_required: bool = True,
) -> APIRouter:
    """Strategy promotion by strategy id.

    Scope map: read — READ_STRATEGIES; advance — PROMOTE_STRATEGY;
    approve — APPROVE_STRATEGY.
    """
    router = APIRouter(prefix="/api/v1/promotion/strategies", tags=["promotion"])
    flow = StrategyPromotion(store, registry, backtests, gates)

    def _scope(perm: Permission) -> Any:
        if not auth_required:

            async def _noop() -> None:
                return None

            return Depends(_noop)
        return Depends(require_scopes(perm, settings=jwt_settings))

    read_guard = _scope(Permission.READ_STRATEGIES)
    promote_guard = _scope(Permission.PROMOTE_STRATEGY)
    approve_guard = _scope(Permission.APPROVE_STRATEGY)

    # Before "/{strategy_id}", so the path is not read as an id.
    @router.get("/skipped")
    async def skipped_strategies(_principal: AuthenticatedPrincipal | None = read_guard) -> dict[str, Any]:
        return {"strategy_ids": await flow.skipped()}

    @router.get("/{strategy_id}")
    async def promotion_state(
        strategy_id: str = StrategyId, _principal: AuthenticatedPrincipal | None = read_guard
    ) -> dict[str, Any]:
        strategy = await flow.strategy(strategy_id)
        return _state(strategy, await flow.candidate(strategy))

    @router.post("/{strategy_id}/advance")
    async def advance(
        request: AdvanceRequest,
        strategy_id: str = StrategyId,
        principal: AuthenticatedPrincipal | None = promote_guard,
    ) -> dict[str, Any]:
        return await _advance(flow, strategy_id, request, principal, approving=False)

    @router.post("/{strategy_id}/approve")
    async def approve(
        request: ApproveRequest,
        strategy_id: str = StrategyId,
        principal: AuthenticatedPrincipal | None = approve_guard,
    ) -> dict[str, Any]:
        state = await _advance(flow, strategy_id, request, principal, approving=True)
        logger.info(
            "promotion_strategy_approved", strategy_id=strategy_id, note=request.note, operator=request.operator
        )
        return state

    @router.post("/{strategy_id}/skip-gates")
    async def skip_gates(
        request: SkipGatesRequest,
        strategy_id: str = StrategyId,
        principal: AuthenticatedPrincipal | None = approve_guard,
    ) -> dict[str, Any]:
        return await _skip_gates(flow, strategy_id, request, principal)

    return router
