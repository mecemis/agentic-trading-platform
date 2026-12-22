"""Operator command API for backtests (mounted on backtest-engine-svc).

The api-gateway proxies ``/api/v1/ops/backtest/*`` here. Reuses the in-process
engine + isolated ``backtest.*`` store. Catalog surfaces killed/retired
strategies (clearly labelled) as still-selectable; results carry equity/drawdown
curves, trades, and warnings.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backtest_engine_svc.jobs.models import BacktestJob
from backtest_engine_svc.jobs.repository import normalize_numerics
from backtest_engine_svc.jobs.service import (
    BacktestCapError,
    BacktestService,
    BacktestServiceError,
)

router = APIRouter(prefix="/api/v1/ops/backtest", tags=["ops-backtest"])

_service: BacktestService | None = None


def init_backtest_ops_routes(service: BacktestService) -> None:
    global _service  # noqa: PLW0603
    _service = service


def _svc() -> BacktestService:
    if _service is None:
        raise HTTPException(status_code=503, detail="backtest service not initialized")
    return _service


class BacktestCreateRequest(BaseModel):
    model_config = {"frozen": True}

    strategy_ids: list[str] = Field(min_length=1, description="One or more registered strategy ids")
    symbol: str = Field(min_length=1)
    exchange: str = Field(default="binance")
    market_type: str = Field(default="perp")
    interval: str = Field(description="1m/5m/15m/1h/4h/1d")
    start: datetime
    end: datetime
    config_source: str = Field(default="baseline", description="baseline | saved_version | override")
    overrides: dict[str, Any] | None = Field(default=None, description="Research-only safe param overrides")
    initial_capital: float = Field(default=100_000.0, gt=0)
    slippage_bps: float = Field(default=5.0, ge=0)
    fee_rate_bps: float = Field(default=10.0, ge=0)
    leverage: float = Field(default=1.0, gt=0)
    data_policy: str = Field(default="available_only", description="available_only | backfilled_first")
    requested_by: str = Field(default="operator")
    correlation_id: str | None = Field(default=None)


def _job_to_dict(job: BacktestJob) -> dict[str, Any]:
    # normalize_numerics: Decimal fields (capital, costs, progress) must reach
    # the dashboard as JSON numbers, not pydantic's default Decimal-as-string.
    return cast(
        "dict[str, Any]",
        normalize_numerics(
            {
                "job_id": job.id,
                "strategy_id": job.strategy_id,
                "strategy_family": job.strategy_family,
                "strategy_version": job.strategy_version,
                "symbol": job.symbol,
                "exchange": job.exchange,
                "market_type": job.market_type,
                "interval": job.interval,
                "start": job.start_ts.isoformat(),
                "end": job.end_ts.isoformat(),
                "config_source": job.config_source,
                "config_snapshot": job.config_snapshot,
                "is_research_override": job.is_research_override,
                "overrides": job.overrides,
                "cost": {"slippage_bps": job.slippage_bps, "fee_rate_bps": job.fee_rate_bps},
                "leverage": job.leverage,
                "initial_capital": job.initial_capital,
                "execution_model": job.execution_model,
                "code_git_sha": job.code_git_sha,
                "engine_version": job.engine_version,
                "data_policy": job.data_policy,
                "status": job.status,
                "progress_pct": job.progress_pct,
                "error": job.error,
                "result_id": job.result_id,
                "requested_by": job.requested_by,
            }
        ),
    )


@router.get("/catalog", summary="Strategy catalog with lifecycle status labels")
async def catalog() -> dict[str, Any]:
    try:
        items = await _svc().get_catalog()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"registry unavailable: {exc}") from exc
    return {"strategies": items}


@router.post("", summary="Create backtest job(s)", status_code=202)
async def create_backtest(body: BacktestCreateRequest) -> dict[str, Any]:
    try:
        created = await _svc().create(
            strategy_ids=body.strategy_ids,
            symbol=body.symbol,
            exchange=body.exchange,
            market_type=body.market_type,
            interval=body.interval,
            start=body.start,
            end=body.end,
            config_source=body.config_source,
            overrides=body.overrides,
            initial_capital=body.initial_capital,
            slippage_bps=body.slippage_bps,
            fee_rate_bps=body.fee_rate_bps,
            leverage=body.leverage,
            data_policy=body.data_policy,
            requested_by=body.requested_by,
            correlation_id=body.correlation_id,
        )
    except BacktestServiceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BacktestCapError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    return {"jobs": created}


@router.get("/compare", summary="Compare up to 3 backtest runs side-by-side")
async def compare(ids: str = Query(description="Comma-separated job ids (max 3)")) -> dict[str, Any]:
    job_ids = [j for j in ids.split(",") if j.strip()]
    try:
        return await _svc().compare(job_ids)
    except BacktestServiceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/results", summary="Completed runs with headline metrics (no curves or trades)")
async def list_results(limit: int = Query(default=100, ge=1, le=200)) -> dict[str, Any]:
    # Declared before /{job_id} so "results" is not read as a job id.
    return {"runs": await _svc().list_result_summaries(limit=limit)}


@router.get("", summary="List backtest jobs")
async def list_backtests(
    status: str | None = Query(default=None),
    strategy: str | None = Query(default=None),
    symbol: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    jobs = await _svc().list_jobs(status=status, strategy_id=strategy, symbol=symbol, limit=limit)
    return {"jobs": [_job_to_dict(j) for j in jobs]}


@router.get("/{job_id}", summary="Backtest job status")
async def get_backtest(job_id: str) -> dict[str, Any]:
    job = await _svc().get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="backtest job not found")
    return _job_to_dict(job)


@router.get("/{job_id}/result", summary="Full backtest result (metrics + curves + trades)")
async def get_backtest_result(job_id: str) -> dict[str, Any]:
    job = await _svc().get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="backtest job not found")
    result = await _svc().get_result(job_id)
    if result is None:
        raise HTTPException(status_code=409, detail=f"result not available (job status={job.status})")
    return {"job": _job_to_dict(job), "result": result}


@router.post("/{job_id}/cancel", summary="Cancel a backtest job")
async def cancel_backtest(job_id: str) -> dict[str, Any]:
    cancelled = await _svc().cancel(job_id)
    if not cancelled:
        raise HTTPException(status_code=409, detail="job is not cancellable (already terminal or missing)")
    return {"job_id": job_id, "status": "cancelled"}
