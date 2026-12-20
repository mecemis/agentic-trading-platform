"""Application service for operator backtests — catalog, create, results, compare.

Called by the ops command API. ``create`` fans one request across the selected
strategies (1..N), captures the full reproducibility envelope per job (family,
config snapshot + source, cost/leverage/execution, git sha, engine version,
requester), enforces caps, and idempotently inserts queued jobs. It NEVER
triggers a backfill: ``data_policy='backfilled_first'`` is rejected with guidance
to run a backfill job first (the operator must explicitly approve any DB write).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from backtest_engine_svc.catalog import fetch_catalog
from backtest_engine_svc.jobs import repository
from backtest_engine_svc.jobs.models import BacktestJob

_MAX_COMPARE = 3


@dataclass(frozen=True)
class BacktestCaps:
    max_concurrent_backtests: int = 4
    max_backtest_range_days: int = 3650
    max_compare: int = _MAX_COMPARE


class BacktestServiceError(ValueError):
    """Bad request (maps to HTTP 422)."""


class BacktestCapError(RuntimeError):
    """Cap exceeded (maps to HTTP 429)."""


def resolve_git_sha() -> str | None:
    """Best-effort short git SHA for reproducibility metadata (cached by caller)."""
    try:
        out = subprocess.run(  # noqa: S603
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        sha = out.stdout.strip()
        return sha or None
    except Exception:
        return None


def _idempotency_key(
    *,
    strategy_id: str,
    symbol: str,
    interval: str,
    start: datetime,
    end: datetime,
    overrides: dict[str, Any] | None,
    requested_by: str,
) -> str:
    parts = "|".join(
        [
            strategy_id,
            symbol.upper(),
            interval,
            start.isoformat(),
            end.isoformat(),
            json.dumps(overrides or {}, sort_keys=True),
            requested_by.lower(),
        ]
    )
    return hashlib.sha256(parts.encode()).hexdigest()[:32]


class BacktestService:
    def __init__(
        self,
        *,
        session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]],
        http_client: httpx.AsyncClient,
        registry_url: str,
        caps: BacktestCaps,
        now_fn: Callable[[], datetime],
        engine_version: str = "0.1.0",
        git_sha: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._http = http_client
        self._registry_url = registry_url
        self._caps = caps
        self._now = now_fn
        self._engine_version = engine_version
        self._git_sha = git_sha

    async def get_catalog(self) -> list[dict[str, Any]]:
        return await fetch_catalog(self._http, self._registry_url)

    async def create(
        self,
        *,
        strategy_ids: list[str],
        symbol: str,
        exchange: str,
        market_type: str,
        interval: str,
        start: datetime,
        end: datetime,
        config_source: str,
        overrides: dict[str, Any] | None,
        initial_capital: float,
        slippage_bps: float,
        fee_rate_bps: float,
        leverage: float,
        data_policy: str,
        requested_by: str,
        correlation_id: str | None,
    ) -> list[dict[str, Any]]:
        if end <= start:
            raise BacktestServiceError("end must be strictly after start")
        if (end - start).days > self._caps.max_backtest_range_days:
            raise BacktestCapError(f"range exceeds max_backtest_range_days ({self._caps.max_backtest_range_days})")
        if data_policy == "backfilled_first":
            raise BacktestServiceError(
                "backtests never backfill; run a candle backfill job first, then retry with data_policy=available_only"
            )
        if not strategy_ids:
            raise BacktestServiceError("at least one strategy_id is required")

        catalog = {c["strategy_id"]: c for c in await self.get_catalog()}
        is_research = bool(overrides)

        created: list[dict[str, Any]] = []
        async with self._session_factory() as session:
            active = await repository.count_active(session)
            if active + len(strategy_ids) > self._caps.max_concurrent_backtests:
                raise BacktestCapError(
                    f"would exceed max_concurrent_backtests ({self._caps.max_concurrent_backtests}); {active} active"
                )
            for sid in strategy_ids:
                item = catalog.get(sid)
                if item is None:
                    raise BacktestServiceError(f"unknown strategy_id: {sid}")
                if not item["backtestable"]:
                    raise BacktestServiceError(f"{sid} (family {item['family']}) is not backtestable from candles")
                params = {
                    "idempotency_key": _idempotency_key(
                        strategy_id=sid,
                        symbol=symbol,
                        interval=interval,
                        start=start,
                        end=end,
                        overrides=overrides,
                        requested_by=requested_by,
                    ),
                    "strategy_id": sid,
                    "strategy_family": item["family"],
                    "strategy_version": item.get("version"),
                    "config_source": config_source,
                    "config_snapshot": json.dumps(item.get("parameters", {})),
                    "overrides": json.dumps(overrides) if overrides else None,
                    "is_research_override": is_research,
                    "symbol": symbol.upper(),
                    "exchange": exchange,
                    "market_type": market_type,
                    "interval": interval,
                    "start_ts": start,
                    "end_ts": end,
                    "initial_capital": initial_capital,
                    "slippage_bps": slippage_bps,
                    "fee_rate_bps": fee_rate_bps,
                    "leverage": leverage,
                    "execution_model": "fill_simulator",
                    "code_git_sha": self._git_sha,
                    "engine_version": self._engine_version,
                    "model_dependencies": json.dumps({"status_label": item.get("status_label")}),
                    "coverage_first": None,
                    "coverage_last": None,
                    "data_policy": data_policy,
                    "requested_by": requested_by,
                    "correlation_id": correlation_id,
                }
                job, was_created = await repository.create_or_get(session, params=params)
                created.append({"strategy_id": sid, "job_id": job.id, "status": job.status, "created": was_created})
        return created

    async def get_job(self, job_id: str) -> BacktestJob | None:
        async with self._session_factory() as session:
            return await repository.get_job(session, job_id)

    async def list_jobs(
        self, *, status: str | None, strategy_id: str | None, symbol: str | None, limit: int
    ) -> list[BacktestJob]:
        async with self._session_factory() as session:
            return await repository.list_jobs(
                session, status=status, strategy_id=strategy_id, symbol=symbol, limit=limit
            )

    async def get_result(self, job_id: str) -> dict[str, Any] | None:
        async with self._session_factory() as session:
            return await repository.get_result(session, job_id)

    async def list_result_summaries(self, *, limit: int) -> list[dict[str, Any]]:
        async with self._session_factory() as session:
            return await repository.list_result_summaries(session, limit=limit)

    async def compare(self, job_ids: list[str]) -> dict[str, Any]:
        if len(job_ids) > self._caps.max_compare:
            raise BacktestServiceError(f"compare is limited to {self._caps.max_compare} runs")
        runs: list[dict[str, Any]] = []
        async with self._session_factory() as session:
            for jid in job_ids:
                job = await repository.get_job(session, jid)
                result = await repository.get_result(session, jid)
                runs.append({"job_id": jid, "job": _job_summary(job) if job else None, "result": result})
        return {"runs": runs}

    async def cancel(self, job_id: str) -> bool:
        async with self._session_factory() as session:
            return await repository.request_cancel(session, job_id, now=self._now())


def _job_summary(job: BacktestJob) -> dict[str, Any]:
    return {
        "job_id": job.id,
        "strategy_id": job.strategy_id,
        "strategy_family": job.strategy_family,
        "strategy_version": job.strategy_version,
        "symbol": job.symbol,
        "interval": job.interval,
        "status": job.status,
        "is_research_override": job.is_research_override,
    }
