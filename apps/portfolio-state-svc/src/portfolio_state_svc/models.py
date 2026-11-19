"""Database models for the Portfolio State Service.

Schema: portfolio

These models represent the canonical source of truth for all portfolio state:
positions, balances, capital allocation, and periodic snapshots.

INVARIANT: Positions are tracked per (environment, symbol, strategy_id) — NOT per
(environment, symbol). See critical invariant #6 in CLAUDE.md.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, Float, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from platform_config import Base, get_clock


def _utc_now() -> datetime:
    """Return current UTC time via the platform clock abstraction."""
    return get_clock().now()


def _new_uuid() -> uuid.UUID:
    """Generate a new UUID for primary keys."""
    return uuid.uuid4()


class PortfolioBalance(Base):
    """Canonical balance record.

    One row per trading environment. Represents the authoritative equity
    and balance state for the portfolio.
    """

    __tablename__ = "balances"
    __table_args__ = {"schema": "portfolio"}

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=_new_uuid,
    )
    environment: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        unique=True,
        index=True,
    )
    total_equity: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
        default=0.0,
        doc="Total portfolio equity (balance + unrealized P&L).",
    )
    available_balance: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
        default=0.0,
        doc="Cash available for new positions.",
    )
    margin_used: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
        default=0.0,
        doc="Total margin currently committed to open positions.",
    )
    unrealized_pnl: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
        default=0.0,
        doc="Sum of unrealized P&L across all positions.",
    )
    realized_pnl_today: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
        default=0.0,
        doc="Running total of realized P&L for the current trading day.",
    )
    peak_equity: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
        default=0.0,
        doc="Highest equity observed (for drawdown tracking).",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )

    def __repr__(self) -> str:
        return f"<PortfolioBalance env={self.environment} equity={self.total_equity} avail={self.available_balance}>"


class PortfolioPosition(Base):
    """Canonical position record -- per (environment, venue, symbol, strategy_id).

    Each row represents the current state of one position. When a position
    is fully closed (quantity=0), the side is set to 'flat' and the row
    is retained for audit purposes.

    ``venue`` joined the key in multi-venue V3 (platform invariant #6 as
    amended): the same symbol held on two exchanges is two positions on two
    books, and collapsing them into one row makes the second venue's fill
    overwrite the first's.
    """

    __tablename__ = "positions"
    __table_args__ = (
        UniqueConstraint(
            "environment",
            "venue",
            "symbol",
            "strategy_id",
            name="uq_portfolio_pos",
        ),
        {"schema": "portfolio"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=_new_uuid,
    )
    environment: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        index=True,
    )
    venue: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
        doc="Execution venue this position is held on (platform_models.venue).",
    )
    symbol: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        index=True,
    )
    strategy_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        index=True,
    )
    side: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="flat",
        doc="Position direction: long | short | flat.",
    )
    quantity: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
        default=0.0,
    )
    avg_entry_price: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
        default=0.0,
    )
    current_price: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
        default=0.0,
    )
    unrealized_pnl: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
        default=0.0,
    )
    realized_pnl: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
        default=0.0,
    )
    position_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="directional",
        doc="Position type: directional | hedge | pair_leg.",
    )
    opened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )
    # Triple-barrier exit state captured at position open. NULL for
    # positions opened by strategies without triple-barrier exits or
    # for positions opened before this column existed (migration 0016).
    # The watchdog `barrier_breach` rule (added in Day 4 of the Phase B
    # series) reads this and fires when SL hit, TP hit, or time barrier
    # exceeded. NULL rows are skipped — preserving today's behaviour.
    barrier_state: Mapped[dict[str, Any] | None] = mapped_column(
        # ``none_as_null=True`` is critical for the conditional barrier
        # refresh logic in ``service._handle_position_event``. Without
        # it, SQLAlchemy serialises Python ``None`` as the JSONB ``null``
        # literal (which is NOT NULL in SQL terms), defeating the
        # ``EXCLUDED.barrier_state IS NOT NULL`` guard that distinguishes
        # "fresh open with barriers" from "modify / close" events.
        # Surfaced 2026-05-09 by the momentum-btc-v2 kill-and-resurrect
        # loop where stale barriers carried across position cycles.
        JSONB(none_as_null=True),
        nullable=True,
        default=None,
        doc=(
            "Triple-barrier exit state. JSON shape: "
            "{stop_loss?: str, take_profit?: str, max_holding_bars?: int, "
            "bar_interval_seconds?: int, opened_at_iso?: iso_timestamp}."
        ),
    )
    # Phase 1 of order-management architecture (migration 0022).
    # Resolved exit-method enum string. Watchdog dispatches on this:
    # 'trailing_with_signal_flip', 'triple_barrier', 'fixed_sl_tp', etc.
    # NULL for positions opened before this column existed; the watchdog
    # treats them as 'fixed_sl_tp' (legacy behavior).
    exit_method: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        default=None,
        doc="Resolved exit-method enum (Phase 1 order-management).",
    )
    # Realized exchange-side leverage for this position. NUMERIC(5,2),
    # range [0.01, 999.99]. Populated by live-execution-svc after
    # ``set_leverage`` returns success. NULL for positions on paper
    # environment or pre-Phase 4.
    leverage_used: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 2),
        nullable=True,
        default=None,
        doc="Realized exchange leverage (Phase 4 order-management).",
    )
    # Trailing-stop state (Phase 2). JSON shape:
    #   {
    #     "high_water_mark": "78500.00",  # for long; reversed for short
    #     "trail_atr_mult": 2.0,
    #     "trail_distance_bps": null,
    #     "current_trail_price": "76930.00",
    #     "activated_at_iso": "2026-05-18T12:00:00Z"
    #   }
    # ``none_as_null=True`` so SQLAlchemy serialises Python None as SQL
    # NULL rather than JSONB null literal — matches the barrier_state
    # convention above. NULL for positions whose exit_method doesn't
    # use trailing.
    trailing_stop_state: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
        default=None,
        doc="Trailing-stop state (Phase 2 order-management).",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )

    def __repr__(self) -> str:
        return f"<PortfolioPosition {self.symbol} {self.side} qty={self.quantity} strategy={self.strategy_id}>"


class AllocationState(Base):
    """Capital allocation per strategy.

    Tracks the target weight, actual weight, and ceiling for each strategy.
    The allocation budget is a ceiling -- it constrains position sizing but
    never overrides risk limits (critical invariant #7).
    """

    __tablename__ = "allocation_state"
    __table_args__ = (
        UniqueConstraint(
            "environment",
            "strategy_id",
            name="uq_allocation_env_strategy",
        ),
        {"schema": "portfolio"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=_new_uuid,
    )
    environment: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        index=True,
    )
    strategy_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        index=True,
    )
    allocated_weight: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        doc="Target weight for this strategy (0.0 to 1.0).",
    )
    current_weight: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        doc="Actual weight based on current positions.",
    )
    max_weight: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.1,
        doc="Ceiling from strategy config (0.0 to 1.0).",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )

    def __repr__(self) -> str:
        return (
            f"<AllocationState strategy={self.strategy_id} "
            f"alloc={self.allocated_weight:.2f} "
            f"current={self.current_weight:.2f} "
            f"max={self.max_weight:.2f}>"
        )


class PortfolioSnapshot(Base):
    """Periodic portfolio snapshots for historical tracking.

    Created every analytics cycle (~30 seconds) to provide a time series
    of portfolio state for dashboards and auditing.
    """

    __tablename__ = "snapshots"
    __table_args__ = {"schema": "portfolio"}

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=_new_uuid,
    )
    environment: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        index=True,
    )
    total_equity: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
    )
    available_balance: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
    )
    unrealized_pnl: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
    )
    gross_exposure: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
    )
    net_exposure: Mapped[float] = mapped_column(
        Numeric(precision=20, scale=8),
        nullable=False,
    )
    concentration_hhi: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
    )
    active_positions: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )
    active_strategies: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )
    snapshot_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        index=True,
    )

    def __repr__(self) -> str:
        return f"<PortfolioSnapshot env={self.environment} equity={self.total_equity} at={self.snapshot_at}>"
