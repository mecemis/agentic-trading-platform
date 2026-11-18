"""Database models for the Risk Engine Service.

Schema: trading

The RiskState table tracks current risk utilization for fast reads.
It is the authoritative source of truth for risk state, with Redis
serving as a cache layer for sub-millisecond lookups.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Float, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from platform_config import Base, get_clock


def _utc_now() -> datetime:
    """Return current UTC time via the platform clock abstraction."""
    return get_clock().now()


def _new_uuid() -> uuid.UUID:
    """Generate a new UUID for primary keys."""
    return uuid.uuid4()


class RiskState(Base):
    """Tracks current risk utilization for fast reads.

    One row per trading environment. Updated transactionally after
    every fill, kill-switch toggle, or daily reset.

    INVARIANT: If this table is unreachable, the risk engine MUST reject
    all trade intents (fail-closed).
    """

    __tablename__ = "risk_state"
    __table_args__ = {"schema": "trading"}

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

    # --- Daily P&L tracking ---
    # Type annotation widened to ``Decimal | float`` because the column
    # is ``NUMERIC(18,8)`` and SQLAlchemy returns ``Decimal`` from such
    # columns. Python code accumulates onto it via the
    # ``_accumulate_daily_pnl`` helper which always returns ``Decimal``,
    # so the ORM object holds Decimal between fills. The float side of
    # the union covers cold-start defaults (``0.0``) and JSON-cache
    # round-trips, both of which are consumed via the same helper that
    # tolerates both types. See ``risk_engine_svc.state``.
    daily_pnl: Mapped[Decimal | float] = mapped_column(
        Numeric(precision=18, scale=8),
        default=Decimal("0"),
        doc="Running total P&L for the current day (USD).",
    )
    daily_loss_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        doc="Count of consecutive losing trades today.",
    )

    # --- Drawdown tracking ---
    peak_equity: Mapped[float] = mapped_column(
        Numeric(precision=18, scale=8),
        default=0.0,
        doc="Highest portfolio equity observed (for drawdown calculation).",
    )
    current_drawdown_pct: Mapped[float] = mapped_column(
        Float,
        default=0.0,
        doc="Current drawdown from peak equity as a percentage.",
    )

    # --- Position and exposure ---
    open_position_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        doc="Number of currently open positions across all strategies.",
    )
    gross_exposure: Mapped[float] = mapped_column(
        Numeric(precision=18, scale=8),
        default=0.0,
        doc="Sum of absolute notional values of all positions.",
    )
    net_exposure: Mapped[float] = mapped_column(
        Numeric(precision=18, scale=8),
        default=0.0,
        doc="Net directional exposure (longs - shorts) in USD.",
    )

    # --- Kill switch ---
    kill_switch_active: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        doc="When True, ALL trade intents are rejected immediately.",
    )
    kill_switch_reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        default=None,
        doc="Human-readable reason for kill switch activation.",
    )
    kill_switch_activated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
        doc="Timestamp when kill switch was activated.",
    )

    # --- Operational controls ---
    maintenance_mode: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        doc="When True, new position openings are blocked; closes allowed.",
    )
    global_risk_multiplier: Mapped[float] = mapped_column(
        Float,
        default=1.0,
        doc="Multiplier applied to risk thresholds. <1 tightens limits.",
    )
    disabled_symbols: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        doc="List of symbols that are blocked from trading.",
    )

    # --- Metadata ---
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        onupdate=_utc_now,
        doc="Last time this state row was modified.",
    )

    def __repr__(self) -> str:
        return (
            f"<RiskState env={self.environment} "
            f"kill_switch={self.kill_switch_active} "
            f"positions={self.open_position_count}>"
        )
