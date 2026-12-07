"""Audit event consumer service.

Subscribes to all audit-relevant NATS subjects and persists events
to the append-only audit.events table. Uses batched writes for
efficiency — events are buffered and flushed periodically or when
the batch reaches the configured size.
"""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Any

from audit_svc.config import AuditSettings
from audit_svc.models import AuditEvent
from platform_config import get_clock, get_nats
from platform_config.database import get_session
from platform_events.streams import Streams
from platform_observability import get_logger

logger = get_logger(__name__)


class AuditService:
    """Subscribes to audit-relevant events and persists them.

    The service maintains an in-memory buffer of pending events and
    flushes them to PostgreSQL either when the buffer reaches
    ``batch_size`` or every ``flush_interval_s`` seconds, whichever
    comes first.
    """

    AUDIT_SUBJECTS: tuple[str, ...] = (
        "audit.>",
        "gov.>",
        "signals.*.intent.approved.*",
        "signals.*.intent.rejected.*",
        "orders.*.filled.*",
        "system.>",
        # The risk engine's per-decision records (risk.evaluation.completed).
        "risk.audit",
    )

    def __init__(self, settings: AuditSettings) -> None:
        self._settings = settings
        self._buffer: deque[dict[str, Any]] = deque()
        self._flush_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._running = False
        self._events_received = 0
        self._events_persisted = 0
        self._flush_errors = 0

    @property
    def status(self) -> dict[str, Any]:
        """Return current service status metrics."""
        return {
            "running": self._running,
            "buffer_size": len(self._buffer),
            "events_received": self._events_received,
            "events_persisted": self._events_persisted,
            "flush_errors": self._flush_errors,
        }

    async def start(self) -> None:
        """Subscribe to all audit subjects and start the flush loop."""
        bus = get_nats()
        self._running = True

        # Subscribe to each audit-relevant subject with durable consumers
        for subject in self.AUDIT_SUBJECTS:
            durable_name = f"audit-svc-{subject.replace('.', '-').replace('*', 'all').replace('>', 'wildcard')}"
            await bus.subscribe(
                subject=subject,
                durable=durable_name,
                handler=self._handle_event,
                stream=Streams.for_subject(subject),
            )
            logger.info("audit_subscribed", subject=subject, durable=durable_name)

        # Start the periodic flush loop
        self._flush_task = asyncio.create_task(self._flush_loop())
        logger.info(
            "audit_service_started",
            subjects=list(self.AUDIT_SUBJECTS),
            batch_size=self._settings.batch_size,
            flush_interval_s=self._settings.flush_interval_s,
        )

    async def stop(self) -> None:
        """Stop the flush loop and flush remaining events."""
        self._running = False

        if self._flush_task is not None:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass

        # Final flush to persist any remaining buffered events
        if self._buffer:
            await self._flush_batch()

        logger.info(
            "audit_service_stopped",
            events_received=self._events_received,
            events_persisted=self._events_persisted,
        )

    async def _handle_event(self, raw_payload: dict[str, Any]) -> None:
        """Handle an incoming NATS message by buffering it for batch write."""
        self._events_received += 1

        try:
            parsed = self._parse_event(raw_payload)
            self._buffer.append(parsed)

            logger.debug(
                "audit_event_buffered",
                event_type=parsed.get("event_type"),
                buffer_size=len(self._buffer),
            )

            # Flush immediately if buffer is full
            if len(self._buffer) >= self._settings.batch_size:
                await self._flush_batch()

        except Exception as exc:
            logger.error(
                "audit_event_parse_error",
                error=str(exc),
                raw_keys=list(raw_payload.keys()) if isinstance(raw_payload, dict) else "not_dict",
            )

    def _parse_event(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Parse a raw NATS payload into audit event fields.

        Handles both full EventEnvelope payloads and simpler messages.
        Extracts action and target from the event_type or metadata.
        """
        clock = get_clock()
        event_type = raw.get("event_type", "unknown")

        # Extract action from event_type: last segment(s) after the category
        # e.g., "audit.admin.kill_switch_activated" -> "kill_switch_activated"
        parts = event_type.split(".")
        action = parts[-1] if len(parts) > 1 else event_type

        # Extract actor and target from metadata if present
        metadata = raw.get("metadata", {})
        actor = metadata.get("actor") or raw.get("source", "system")
        target = metadata.get("target") or None

        # Use envelope timestamp if available, otherwise use current time
        timestamp = raw.get("timestamp")
        if isinstance(timestamp, str):
            from datetime import datetime

            try:
                created_at = datetime.fromisoformat(timestamp)
            except ValueError:
                created_at = clock.now()
        else:
            created_at = clock.now()

        return {
            "event_id": raw.get("event_id", ""),
            "event_type": event_type,
            "source": raw.get("source", "unknown"),
            "environment": raw.get("environment", "paper"),
            "trace_id": raw.get("trace_id"),
            "actor": actor,
            "action": action,
            "target": target,
            "payload": raw.get("payload", {}),
            # ``event_metadata`` is the Python attribute name; the
            # underlying DB column is still ``metadata`` (see
            # ``audit_svc.models.AuditEvent`` for why we renamed at the
            # Python level — ``metadata`` is reserved by SQLAlchemy's
            # DeclarativeBase).
            "event_metadata": metadata,
            "created_at": created_at,
        }

    async def _flush_loop(self) -> None:
        """Periodically flush the event buffer to the database."""
        clock = get_clock()
        while self._running:
            try:
                await clock.sleep(self._settings.flush_interval_s)
                if self._buffer:
                    await self._flush_batch()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("audit_flush_loop_error", error=str(exc))
                self._flush_errors += 1

    async def _flush_batch(self) -> None:
        """Write pending audit events to the database.

        Uses a lock to prevent concurrent flushes. Events are drained
        from the buffer under the lock to avoid double-writes.
        """
        async with self._lock:
            if not self._buffer:
                return

            # Drain the buffer into a local list
            batch: list[dict[str, Any]] = []
            while self._buffer and len(batch) < self._settings.batch_size:
                batch.append(self._buffer.popleft())

            count = len(batch)
            logger.debug("audit_flushing", count=count)

            try:
                async with get_session() as session:
                    for event_data in batch:
                        event = AuditEvent(**event_data)
                        session.add(event)

                self._events_persisted += count
                logger.info(
                    "audit_batch_flushed",
                    count=count,
                    total_persisted=self._events_persisted,
                )

            except Exception as exc:
                # Put events back at the front of the buffer for retry
                for event_data in reversed(batch):
                    self._buffer.appendleft(event_data)

                self._flush_errors += 1
                logger.error(
                    "audit_flush_error",
                    error=str(exc),
                    count=count,
                    buffer_size=len(self._buffer),
                )
