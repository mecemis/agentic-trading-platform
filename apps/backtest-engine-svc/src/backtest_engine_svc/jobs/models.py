"""Domain types for the operator backtest job model."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


class BacktestJobStatus:
    """Job status vocabulary (mirrors the migration 0033 CHECK constraint)."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    TERMINAL = frozenset({COMPLETED, FAILED, CANCELLED})
    ACTIVE = frozenset({QUEUED, RUNNING})


@dataclass(frozen=True)
class BacktestJob:
    """One row of ``backtest.backtest_jobs`` (the reproducibility envelope)."""

    id: str
    idempotency_key: str
    strategy_id: str | None
    strategy_family: str
    strategy_version: str | None
    config_source: str
    config_snapshot: dict[str, Any]
    overrides: dict[str, Any] | None
    is_research_override: bool
    symbol: str
    exchange: str
    market_type: str
    interval: str
    start_ts: datetime
    end_ts: datetime
    initial_capital: float
    slippage_bps: float
    fee_rate_bps: float
    leverage: float
    execution_model: str
    code_git_sha: str | None
    engine_version: str | None
    data_policy: str
    status: str
    progress_pct: float
    error: str | None
    requested_by: str
    result_id: str | None = None
    correlation_id: str | None = None
    coverage_first: datetime | None = None
    coverage_last: datetime | None = None
    model_dependencies: dict[str, Any] = field(default_factory=dict)

    @property
    def is_terminal(self) -> bool:
        return self.status in BacktestJobStatus.TERMINAL
