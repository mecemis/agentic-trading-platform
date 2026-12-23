"""Operator command API for candle backfill (mounted on market-data-svc).

The api-gateway proxies ``/api/v1/ops/candles/*`` here after enforcing the
operator role + emitting the audit event (v1 auth model). These downstream
endpoints trust the gateway and carry the resolved actor in ``requested_by``.

``POST /backfill`` with ``dry_run: true`` (or ``confirm: false``) returns the
plan WITHOUT writing anything — the operator reviews expected candles / gaps /
caps before the confirming call actually creates the job.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from market_data_svc.backfill.models import BackfillJob
from market_data_svc.backfill.planning import BackfillPlanError
from market_data_svc.backfill.service import (
    BackfillCapError,
    BackfillPlan,
    BackfillService,
)

router = APIRouter(prefix="/api/v1/ops/candles", tags=["ops-backfill"])

_service: BackfillService | None = None
#: Whether jobs may be created and run. Off (the default), coverage and
#: dry-run plans still answer, so the backtest page can say what is missing.
_backfill_enabled: bool = True

BACKFILL_OFF_DETAIL = (
    "Backfill is off: set MARKET_DATA_BACKFILL_ENABLED=true in .env and restart the services "
    "(make stop-all && make run-all), or pick a window inside the stored candles."
)


def init_ops_routes(service: BackfillService, *, backfill_enabled: bool = True) -> None:
    """Wire the backfill service. Called once at startup."""
    global _service, _backfill_enabled  # noqa: PLW0603
    _service = service
    _backfill_enabled = backfill_enabled


def _svc() -> BackfillService:
    if _service is None:
        raise HTTPException(status_code=503, detail="backfill service not initialized")
    return _service


class BackfillCreateRequest(BaseModel):
    """Create (or dry-run) a candle-backfill job."""

    model_config = {"frozen": True}

    exchange: str = Field(default="binance")
    symbol: str = Field(min_length=1)
    interval: str = Field(description="Chart interval: 1m/5m/15m/1h/4h/1d")
    market_type: str = Field(default="perp", description="perp | spot")
    mode: str = Field(description="requested_range | missing_only | custom | max_history")
    start: datetime | None = Field(default=None, description="Inclusive UTC lower bound")
    end: datetime | None = Field(default=None, description="Exclusive UTC upper bound")
    confirm: bool = Field(default=False, description="Must be true to write; false = dry-run")
    dry_run: bool = Field(default=False, description="Force plan-only, never write")
    requested_by: str = Field(default="operator")
    correlation_id: str | None = Field(default=None)


def _plan_to_dict(plan: BackfillPlan) -> dict[str, Any]:
    return {
        "exchange": plan.exchange,
        "symbol": plan.symbol,
        "market_type": plan.market_type,
        "requested_interval": plan.requested_interval,
        "stored_interval": plan.stored_interval,
        "note": (
            f"{plan.requested_interval} is served from stored {plan.stored_interval}"
            if plan.stored_interval != plan.requested_interval
            else None
        ),
        "mode": plan.mode,
        "start": plan.start.isoformat(),
        "end": plan.end.isoformat(),
        "expected_candles": plan.expected_candles,
        "gaps": [[g.start.isoformat(), g.end.isoformat()] for g in plan.gaps],
        "estimate": {
            "binance_calls": plan.estimate.binance_calls,
            "est_seconds": plan.estimate.est_seconds,
            "is_large": plan.estimate.is_large,
        },
        "symbol_valid": plan.symbol_valid,
        "symbol_reason": plan.symbol_reason,
        "onboard_time": plan.onboard_time.isoformat() if plan.onboard_time is not None else None,
        "cap_violations": list(plan.cap_violations),
        "actionable": plan.actionable and _backfill_enabled,
        "backfill_enabled": _backfill_enabled,
        "idempotency_key": plan.idempotency_key,
    }


def _job_to_dict(job: BackfillJob) -> dict[str, Any]:
    return {
        "job_id": job.id,
        "status": job.status,
        "exchange": job.exchange,
        "symbol": job.symbol,
        "market_type": job.market_type,
        "requested_interval": job.requested_interval,
        "stored_interval": job.interval,
        "mode": job.mode,
        "requested_start": job.requested_start.isoformat(),
        "requested_end": job.requested_end.isoformat(),
        "progress_pct": job.progress_pct,
        "cursor_open_time": job.cursor_open_time.isoformat() if job.cursor_open_time is not None else None,
        "expected_candles": job.expected_candles,
        "candles_fetched": job.candles_fetched,
        "candles_inserted": job.candles_inserted,
        "candles_skipped": job.candles_skipped,
        "gaps_remaining": job.gaps_remaining,
        "error": job.error,
        "requested_by": job.requested_by,
    }


@router.get("/validate-symbol", summary="Validate a symbol against Binance exchangeInfo")
async def validate_symbol(
    symbol: str = Query(min_length=1),
    market_type: str = Query(default="perp"),
) -> dict[str, Any]:
    import time

    svc = _svc()
    result = await svc._exchange_info.validate_symbol(  # noqa: SLF001 — internal accessor is fine here
        market_type=market_type, symbol=symbol, monotonic=time.monotonic()
    )
    info = result.info
    return {
        "symbol": symbol.upper(),
        "market_type": market_type,
        "valid": result.valid,
        "reason": result.reason,
        "status": info.status if info is not None else None,
        "onboard_time": info.onboard_time.isoformat() if info is not None and info.onboard_time is not None else None,
    }


@router.get("/coverage", summary="Local coverage + gap/size plan for a series")
async def coverage(
    symbol: str = Query(min_length=1),
    interval: str = Query(),
    exchange: str = Query(default="binance"),
    market_type: str = Query(default="perp"),
    mode: str = Query(default="missing_only"),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
) -> dict[str, Any]:
    plan = await _build_plan_or_422(
        exchange=exchange,
        symbol=symbol,
        interval=interval,
        market_type=market_type,
        mode=mode,
        start=from_time,
        end=to_time,
        requested_by="operator",
    )
    return _plan_to_dict(plan)


@router.post("/backfill", summary="Create (or dry-run) a candle-backfill job", status_code=202)
async def create_backfill(body: BackfillCreateRequest) -> dict[str, Any]:
    plan = await _build_plan_or_422(
        exchange=body.exchange,
        symbol=body.symbol,
        interval=body.interval,
        market_type=body.market_type,
        mode=body.mode,
        start=body.start,
        end=body.end,
        requested_by=body.requested_by,
    )

    if body.dry_run or not body.confirm:
        return {"dry_run": True, "plan": _plan_to_dict(plan)}
    if not _backfill_enabled:
        raise HTTPException(status_code=409, detail=BACKFILL_OFF_DETAIL)

    try:
        job, created = await _svc().create_job(plan, requested_by=body.requested_by, correlation_id=body.correlation_id)
    except BackfillPlanError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BackfillCapError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc

    return {"dry_run": False, "created": created, "job": _job_to_dict(job)}


@router.get("/backfill", summary="List backfill jobs")
async def list_backfills(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    jobs = await _svc().list_jobs(status=status, limit=limit)
    return {"jobs": [_job_to_dict(j) for j in jobs]}


@router.get("/backfill/{job_id}", summary="Backfill job status")
async def get_backfill(job_id: str) -> dict[str, Any]:
    job = await _svc().get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="backfill job not found")
    return _job_to_dict(job)


@router.post("/backfill/{job_id}/cancel", summary="Cancel a backfill job")
async def cancel_backfill(job_id: str) -> dict[str, Any]:
    cancelled = await _svc().cancel_job(job_id)
    if not cancelled:
        raise HTTPException(status_code=409, detail="job is not cancellable (already terminal or missing)")
    return {"job_id": job_id, "status": "cancelled"}


async def _build_plan_or_422(**kwargs: Any) -> BackfillPlan:
    try:
        return await _svc().build_plan(
            exchange=kwargs["exchange"],
            symbol=kwargs["symbol"],
            requested_interval=kwargs["interval"],
            market_type=kwargs["market_type"],
            mode=kwargs["mode"],
            start=kwargs["start"],
            end=kwargs["end"],
            requested_by=kwargs["requested_by"],
        )
    except BackfillPlanError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
