"""Watchdog domain models — frozen dataclasses for snapshots + findings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID


@dataclass(frozen=True)
class OpenPositionView:
    """A read-side snapshot of one row of portfolio.positions."""

    environment: str
    #: Execution venue the position is held on (multi-venue V3). Part of the
    #: row's identity, and what an auto-close intent must name so the flatten
    #: reaches the exchange the position is actually on.
    venue: str
    symbol: str
    strategy_id: str
    side: str  # 'long' | 'short' | 'flat'
    quantity: float
    avg_entry_price: float
    current_price: float
    unrealized_pnl: float
    opened_at: datetime | None
    updated_at: datetime
    # Triple-barrier exit state captured at position open (Phase B
    # Day 3, PR #112). NULL for positions opened by strategies without
    # ``exit_method='triple_barrier'`` and for legacy positions
    # opened before the column existed.
    #
    # Schema: {stop_loss?: str, take_profit?: str, max_holding_bars?: int,
    #          bar_interval_seconds?: int, opened_at_iso?: iso_timestamp}
    #
    # The ``barrier_breach`` rule reads this; NULL rows are skipped.
    barrier_state: dict[str, Any] | None = None
    # Trailing-stop state captured at position open (Phase 2 of order-management
    # architecture, migration 0022). NULL for positions opened by strategies
    # whose ``exit_method`` doesn't use trailing (e.g. funding_arb, mean_rev) and
    # for legacy positions opened before the column existed.
    #
    # Schema: {high_water_mark: str, trail_atr_mult: float, current_trail_price: str,
    #          activated_at_iso: str}
    #
    # Rule F reads this; NULL rows are skipped.
    trailing_stop_state: dict[str, Any] | None = None


@dataclass(frozen=True)
class Violation:
    """Watchdog finding for one position row at one tick.

    Keyed like the row it came from: positions are per
    (environment, venue, symbol, strategy_id) as of the multi-venue V3
    amendment to invariant #6, so a finding that did not name its venue could
    not be matched back to exactly one position.
    """

    environment: str
    #: Execution venue of the position this finding is about.
    venue: str
    symbol: str
    strategy_id: str
    violation_kind: (
        str  # 'stale_position' | 'drawdown_breach' | 'degraded_strategy' | 'cumulative_loss' | 'barrier_breach'
    )
    detected_at: datetime
    quantity: float
    avg_entry_price: float
    current_unrealized_pnl: float
    detail: dict[str, Any]


@dataclass(frozen=True)
class CloseAttempt:
    """A single attempt to close a violating position this tick."""

    environment: str
    symbol: str
    strategy_id: str
    side: str
    quantity: float
    notional_value: float
    intent_id: str
    trace_id: str


@dataclass(frozen=True)
class CloseOutcome:
    """Result of one CloseAttempt."""

    attempt: CloseAttempt
    result: str  # 'approved_and_published' | 'risk_rejected' | 'http_error' | 'nats_error' | 'skipped'
    detail: str | None = None


@dataclass(frozen=True)
class TickSummary:
    """Outcome of one watchdog tick."""

    tick_id: UUID
    status: str  # 'completed' | 'partial' | 'failed'
    positions_seen: int
    violations_found: int
    by_kind: dict[str, int]
    started_at: datetime
    completed_at: datetime | None
    close_attempted: int = 0
    close_approved_published: int = 0
    close_risk_rejected: int = 0
    close_http_errors: int = 0
    close_nats_errors: int = 0
