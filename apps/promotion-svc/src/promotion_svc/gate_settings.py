"""Gate thresholds an operator saves for each promotion step.

The two steps to paper trading (``backtested``, ``approved``) each have
built-in thresholds in evaluation-svc. An operator may replace the seven risk
gates of a step from the dashboard; promotion-svc reads the saved values on
every advance, so a change applies to the next one. The profit gates
(net PnL and expectancy at least zero) are not editable: no setting lets a
losing run through.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from evaluation_svc.metrics import EDITABLE_GATES, EDITABLE_STAGES, default_thresholds
from fastapi import APIRouter, Depends, HTTPException
from platform_security import AuthenticatedPrincipal, JWTSettings, Permission, require_scopes
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from platform_observability import get_logger

logger = get_logger(__name__)

_TABLE = "strategies.promotion_gate_settings"


class GateSettingsStore(Protocol):
    """Saved thresholds per step; a step with nothing saved uses the defaults."""

    async def get(self, stage: str) -> dict[str, Any]: ...

    async def put(self, stage: str, values: dict[str, Any], *, by: str) -> None: ...

    async def clear(self, stage: str) -> None: ...


class InMemoryGateSettingsStore:
    """Process-local store, for tests and runs without Postgres."""

    def __init__(self) -> None:
        self._values: dict[str, dict[str, Any]] = {}

    async def get(self, stage: str) -> dict[str, Any]:
        return dict(self._values.get(stage, {}))

    async def put(self, stage: str, values: dict[str, Any], *, by: str) -> None:
        self._values = {**self._values, stage: dict(values)}

    async def clear(self, stage: str) -> None:
        self._values = {k: v for k, v in self._values.items() if k != stage}


class PostgresGateSettingsStore:
    """``strategies.promotion_gate_settings``: one row per step that has saved values."""

    def __init__(self, session_factory: Callable[[], AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get(self, stage: str) -> dict[str, Any]:
        async with self._session_factory() as session:
            row = (
                await session.execute(text(f"SELECT thresholds FROM {_TABLE} WHERE stage = :stage"), {"stage": stage})
            ).first()
        return dict(row.thresholds) if row is not None else {}

    async def put(self, stage: str, values: dict[str, Any], *, by: str) -> None:
        async with self._session_factory() as session:
            await session.execute(
                text(
                    f"INSERT INTO {_TABLE} (stage, thresholds, updated_by, updated_at) "
                    "VALUES (:stage, CAST(:thresholds AS JSONB), :by, now()) "
                    "ON CONFLICT (stage) DO UPDATE SET thresholds = EXCLUDED.thresholds, "
                    "updated_by = EXCLUDED.updated_by, updated_at = now()"
                ),
                {"stage": stage, "thresholds": json.dumps(values), "by": by},
            )
            await session.commit()

    async def clear(self, stage: str) -> None:
        async with self._session_factory() as session:
            await session.execute(text(f"DELETE FROM {_TABLE} WHERE stage = :stage"), {"stage": stage})
            await session.commit()


class GateValues(BaseModel):
    """A step's seven editable gates; every one is required, a save replaces the set.

    The bounds mirror :data:`evaluation_svc.metrics.EDITABLE_GATES` (a test pins them).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    min_trades: int = Field(..., ge=1, le=1000, strict=True)
    min_sharpe: float = Field(..., ge=0.0, le=10.0)
    max_drawdown_pct: float = Field(..., ge=1.0, le=100.0)
    min_win_rate: float = Field(..., ge=0.0, le=1.0)
    min_profit_factor: float = Field(..., ge=1.0, le=10.0)
    min_psr: float = Field(..., ge=0.0, le=1.0)
    min_dsr: float = Field(..., ge=0.0, le=1.0)


def _editable(values: dict[str, Any]) -> dict[str, Any]:
    return {k: values[k] for k in EDITABLE_GATES if k in values}


async def effective_thresholds(store: GateSettingsStore, stage: str) -> Mapping[str, Any]:
    """The saved values for ``stage``, or nothing for a step without settings."""
    return await store.get(stage) if stage in EDITABLE_STAGES else {}


async def _view(store: GateSettingsStore) -> dict[str, Any]:
    stages: dict[str, Any] = {}
    for stage in EDITABLE_STAGES:
        defaults = _editable(default_thresholds(stage))
        saved = _editable(await store.get(stage))
        stages[stage] = {"values": {**defaults, **saved}, "defaults": defaults, "custom": bool(saved)}
    bounds = {
        key: {"min": kind(low), "max": kind(high), "integer": kind is int}
        for key, (kind, low, high) in EDITABLE_GATES.items()
    }
    return {"stages": stages, "bounds": bounds}


def _stage_or_404(stage: str) -> str:
    if stage not in EDITABLE_STAGES:
        raise HTTPException(status_code=404, detail=f"No gate settings for '{stage}'; steps: {list(EDITABLE_STAGES)}")
    return stage


def build_gate_router(*, store: GateSettingsStore, jwt_settings: JWTSettings, auth_required: bool = True) -> APIRouter:
    """Read and change the saved gates. Read — READ_STRATEGIES; change — APPROVE_STRATEGY."""
    router = APIRouter(prefix="/api/v1/promotion/gates", tags=["promotion"])

    def _scope(perm: Permission) -> Any:
        if not auth_required:

            async def _noop() -> None:
                return None

            return Depends(_noop)
        return Depends(require_scopes(perm, settings=jwt_settings))

    read_guard = _scope(Permission.READ_STRATEGIES)
    change_guard = _scope(Permission.APPROVE_STRATEGY)

    @router.get("")
    async def gates(_principal: AuthenticatedPrincipal | None = read_guard) -> dict[str, Any]:
        return await _view(store)

    @router.put("/{stage}")
    async def save_gates(
        stage: str, values: GateValues, principal: AuthenticatedPrincipal | None = change_guard
    ) -> dict[str, Any]:
        by = principal.subject if principal else "system"
        await store.put(_stage_or_404(stage), values.model_dump(), by=by)
        logger.info("promotion_gates_saved", stage=stage, values=values.model_dump(), by=by)
        return await _view(store)

    @router.delete("/{stage}")
    async def reset_gates(stage: str, principal: AuthenticatedPrincipal | None = change_guard) -> dict[str, Any]:
        await store.clear(_stage_or_404(stage))
        logger.info("promotion_gates_reset", stage=stage, by=principal.subject if principal else "system")
        return await _view(store)

    return router
