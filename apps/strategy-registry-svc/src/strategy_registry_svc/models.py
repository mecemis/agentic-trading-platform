"""Strategy registry database models."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Float, Integer, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from platform_config.database import Base


class Strategy(Base):
    """A registered strategy definition with versioning and lifecycle state."""

    __tablename__ = "strategies"
    __table_args__ = {"schema": "strategies"}

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    strategy_id: Mapped[str] = mapped_column(
        String(128),
        unique=True,
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    family: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version_major: Mapped[int] = mapped_column(default=1)
    version_minor: Mapped[int] = mapped_column(default=0)
    version_patch: Mapped[int] = mapped_column(default=0)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    parameters: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    parameter_bounds: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    symbols: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    intervals: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    regime_compatibility: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    current_stage: Mapped[str] = mapped_column(String(32), nullable=False, default="proposed", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    max_allocation_pct: Mapped[float] = mapped_column(Float, nullable=False, default=10.0)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False, default="operator")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Phase 1 D2 (migration 0017): why this strategy is inactive.
    # NULL when ``is_active=true``. Controlled vocabulary enforced by
    # check constraint on the table — see migration 0017 docstring.
    deactivation_reason: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)

    def __repr__(self) -> str:
        return (
            f"<Strategy {self.strategy_id} family={self.family} "
            f"stage={self.current_stage} v{self.version_major}.{self.version_minor}.{self.version_patch}>"
        )


class PromotionRecord(Base):
    """An immutable record of a strategy promotion event."""

    __tablename__ = "promotion_records"
    __table_args__ = {"schema": "strategies"}

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    strategy_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        index=True,
    )
    from_stage: Mapped[str] = mapped_column(String(32), nullable=False)
    to_stage: Mapped[str] = mapped_column(String(32), nullable=False)
    promoted_by: Mapped[str] = mapped_column(String(128), nullable=False)
    gate_checks: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    evaluation_summary: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    promoted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    def __repr__(self) -> str:
        return f"<PromotionRecord strategy={self.strategy_id} {self.from_stage}->{self.to_stage}>"


class StrategyFamilyDefaults(Base):
    """Per-family default exit-method config.

    Looked up by strategy-decision-agent when a strategy doesn't override
    ``exit_method`` in its own ``parameters``. Future-promoted strategies
    inherit these defaults automatically based on their ``family`` field.

    See docs/superpowers/specs/2026-05-18-order-management-architecture-design.md
    section 12 (Future-strategy extensibility).
    """

    __tablename__ = "strategy_family_defaults"
    __table_args__ = {"schema": "strategies"}

    family: Mapped[str] = mapped_column(String(64), primary_key=True)
    exit_method: Mapped[str] = mapped_column(String(64), nullable=False)
    trail_atr_mult: Mapped[Decimal | None] = mapped_column(Numeric(6, 3), nullable=True)
    leverage_class_mod: Mapped[Decimal] = mapped_column(
        Numeric(4, 2),
        nullable=False,
        server_default="1.0",
    )
    time_stop_bars: Mapped[int] = mapped_column(Integer, nullable=False, server_default="24")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    def __repr__(self) -> str:
        return f"<StrategyFamilyDefaults family={self.family} exit_method={self.exit_method}>"
