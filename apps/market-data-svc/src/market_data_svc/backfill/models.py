"""Domain types for the candle-backfill job model."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


class BackfillStatus:
    """Job status vocabulary (mirrors the migration 0032 CHECK constraint)."""

    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"

    TERMINAL = frozenset({COMPLETED, PARTIAL, FAILED, CANCELLED})
    ACTIVE = frozenset({QUEUED, RUNNING, PAUSED})


@dataclass(frozen=True)
class BackfillJob:
    """One row of ``market_data.candle_backfill_jobs``."""

    id: str
    idempotency_key: str
    exchange: str
    symbol: str
    binance_symbol: str
    interval: str  # native stored interval actually written
    requested_interval: str
    market_type: str
    mode: str
    requested_start: datetime
    requested_end: datetime
    status: str
    progress_pct: float
    cursor_open_time: datetime | None
    expected_candles: int
    candles_fetched: int
    candles_inserted: int
    candles_skipped: int
    gaps_remaining: list[Any] = field(default_factory=list)
    error: str | None = None
    requested_by: str = "operator"
    correlation_id: str | None = None

    @property
    def is_terminal(self) -> bool:
        return self.status in BackfillStatus.TERMINAL
