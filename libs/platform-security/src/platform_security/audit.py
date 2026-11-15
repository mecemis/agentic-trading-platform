"""Audit entry builder and lightweight publisher.

Services that mutate state should emit an ``AuditEntry`` for every
operator-facing action. The builder captures *what* happened, *who*
caused it, *why*, and *before/after* snapshots — the four questions
an incident responder must be able to answer quickly.

The publisher is decoupled from the entry model so that services can
wire it to NATS, a database, or a test double without changing callers.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from platform_config import get_clock


@dataclass(frozen=True)
class AuditEntry:
    """Immutable record of an auditable action.

    ``before`` and ``after`` must be small JSON-serialisable snapshots —
    never full rows. Large payloads belong in object storage with a
    pointer in the entry.
    """

    event_id: str
    timestamp: str
    service: str
    action: str
    actor: str
    target: str | None
    environment: str
    trace_id: str | None
    reason: str | None
    before: dict[str, Any]
    after: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_audit_entry(
    *,
    service: str,
    action: str,
    actor: str,
    environment: str = "paper",
    target: str | None = None,
    trace_id: str | None = None,
    reason: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditEntry:
    """Construct an ``AuditEntry`` with a UUIDv4 event_id and clock timestamp.

    Using the platform clock instead of the stdlib clock keeps audit
    timestamps consistent with the rest of the system — and lets tests
    freeze time without special-casing audit code.
    """
    return AuditEntry(
        event_id=str(uuid.uuid4()),
        timestamp=get_clock().now().isoformat(),
        service=service,
        action=action,
        actor=actor,
        environment=environment,
        target=target,
        trace_id=trace_id,
        reason=reason,
        before=before or {},
        after=after or {},
        metadata=metadata or {},
    )


class AuditSink(Protocol):
    """Sink abstraction — typically a NATS publisher or database writer."""

    async def write(self, entry: AuditEntry) -> None: ...


class AuditLogger:
    """Thin wrapper around a sink with a consistent logging side-effect.

    Every entry is also written to structured logs at INFO level so
    that ops can correlate audit events with service logs without
    cross-joining two data sources.
    """

    def __init__(self, sink: AuditSink, logger: Any) -> None:
        self._sink = sink
        self._logger = logger

    async def emit(self, entry: AuditEntry) -> None:
        await self._sink.write(entry)
        self._logger.info(
            "audit.event",
            event_id=entry.event_id,
            action=entry.action,
            actor=entry.actor,
            target=entry.target,
            environment=entry.environment,
            trace_id=entry.trace_id,
            reason=entry.reason,
        )
