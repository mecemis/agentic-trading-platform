"""Audit service database models.

The audit_events table is append-only. No UPDATE or DELETE operations
should ever be performed against it. This is the compliance backbone
of the platform — every critical action is captured here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from platform_config.database import Base


class AuditEvent(Base):
    """Append-only audit log entry.

    Each row represents a single auditable event — admin actions,
    governance decisions, risk verdicts, order fills, etc.

    The table lives in the ``audit`` schema for isolation from
    service-specific data.
    """

    __tablename__ = "events"
    __table_args__ = (
        Index("ix_audit_events_event_type", "event_type"),
        Index("ix_audit_events_source", "source"),
        Index("ix_audit_events_actor", "actor"),
        Index("ix_audit_events_target", "target"),
        Index("ix_audit_events_trace_id", "trace_id"),
        Index("ix_audit_events_created_at", "created_at"),
        {"schema": "audit"},
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    event_id: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        nullable=False,
        index=True,
        comment="UUIDv7 event identifier from the EventEnvelope",
    )
    event_type: Mapped[str] = mapped_column(
        String(256),
        nullable=False,
        comment="Dot-delimited event type (e.g. audit.admin.kill_switch_activated)",
    )
    source: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="Service or agent that produced the event",
    )
    environment: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="paper",
        comment="Trading environment (live, paper, backtest, shadow)",
    )
    trace_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="Distributed trace identifier for correlating related events",
    )
    actor: Mapped[str | None] = mapped_column(
        String(256),
        nullable=True,
        comment="Operator, system component, or agent that caused the event",
    )
    action: Mapped[str] = mapped_column(
        String(256),
        nullable=False,
        comment="What happened (e.g. kill_switch_activated, strategy_promoted)",
    )
    target: Mapped[str | None] = mapped_column(
        String(256),
        nullable=True,
        comment="What was affected (strategy_id, symbol, etc.)",
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default="'{}'::jsonb",
        comment="Full event data from the EventEnvelope payload",
    )
    # The DB column is ``metadata`` but we map it to ``event_metadata``
    # at the Python level. ``metadata`` is reserved by SQLAlchemy's
    # ``DeclarativeBase`` as the class-level Metadata accessor —
    # naming an attribute ``metadata`` raises at module import time
    # (``Attribute name 'metadata' is reserved when using the
    # Declarative API``) and prevents the service from booting.
    # Renaming only the Python attribute keeps the wire format and
    # all existing rows untouched.
    event_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default="'{}'::jsonb",
        comment="Extra context (tags, routing hints, etc.)",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="When the event was originally created (from envelope timestamp)",
    )

    def __repr__(self) -> str:
        return f"<AuditEvent id={self.id} type={self.event_type} action={self.action} source={self.source}>"
