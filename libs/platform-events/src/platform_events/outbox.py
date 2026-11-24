"""Transactional outbox pattern for durable NATS event delivery.

The outbox closes the gap between committing a business state change
in Postgres and publishing the event(s) that describe that change to
NATS. Without an outbox, a crash (or broker outage) between DB commit
and NATS publish silently loses the event — downstream services never
learn that the state changed.

Design
------

* Each service owns its own outbox table (e.g. ``trading.paper_event_outbox``).
  The table shape is identical across services — see migration
  ``0006_event_outbox`` — so they share this module's dispatcher
  implementation.
* When a service mutates durable state, it inserts one row per event
  into its outbox table **inside the same SQLAlchemy session** as the
  state mutation. The row holds the full ``EventEnvelope`` as JSONB so
  nothing is reconstructed from business tables at publish time.
* A long-running :class:`OutboxDispatcher` polls the outbox, grabs a
  batch of pending rows with ``SELECT ... FOR UPDATE SKIP LOCKED``,
  publishes each to NATS, and flips the row's ``status`` to
  ``published`` in the same transaction. A publish failure records the
  error and pushes ``next_attempt_at`` forward with exponential backoff.
* After ``max_attempts`` failures a row becomes ``poison`` and is
  skipped until an operator intervenes. It is NOT discarded — keeping
  poison rows in the table is deliberate so they remain forensically
  recoverable and countable in monitoring.

Semantics
---------

* **At-least-once**. A process crash between NATS publish-succeeded and
  the status-update commit will cause the row to be re-published on
  restart. Consumers MUST dedupe on ``envelope.event_id``.
* **In-order within an aggregate** only if the service enqueues events
  in that order (the dispatcher preserves insertion order within a
  batch by ordering on ``created_at, id``). Across aggregates, ordering
  is best-effort.
* **No silent drops**. Every publish attempt is logged. Failed rows are
  visible in the table and counted by Prometheus.

Usage
-----

Define a model for your service's outbox table::

    from platform_events.outbox import make_outbox_model

    PaperEventOutbox = make_outbox_model(
        schema="trading",
        tablename="paper_event_outbox",
    )

Enqueue events in the same session as your state mutation::

    from platform_events.outbox import OutboxEvent, enqueue_events

    async with get_session() as session:
        ...  # mutate business state
        enqueue_events(session, PaperEventOutbox, [
            OutboxEvent(
                subject="signals.paper.order.filled.BTCUSDT",
                event_type="order.filled",
                envelope=envelope.model_dump(mode="json"),
                aggregate_id=order_id,
            ),
        ])
        # session commits on exit -> state change + outbox rows atomic

Start a dispatcher on service startup::

    dispatcher = OutboxDispatcher(
        model=PaperEventOutbox,
        bus=get_nats(),
    )
    await dispatcher.start()
    ...
    await dispatcher.stop()
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, Index, select, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from platform_config import get_clock, get_session
from platform_observability import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Status + data transfer objects
# ---------------------------------------------------------------------------


class OutboxStatus(StrEnum):
    """Lifecycle states for an outbox row.

    * ``PENDING``  — enqueued, waiting to be published.
    * ``PUBLISHED``— successfully handed off to NATS. Terminal.
    * ``POISON``   — exceeded ``max_attempts`` failed publishes. Held in
                     the table for operator triage; the dispatcher will
                     not retry it automatically.
    """

    PENDING = "pending"
    PUBLISHED = "published"
    POISON = "poison"


@dataclass(frozen=True)
class OutboxEvent:
    """A single event to enqueue in the outbox.

    Immutable by design — the outbox is append-only at the producer
    side. Downstream updates (status, attempts, errors) happen on the
    persisted row, not on this DTO.
    """

    subject: str
    event_type: str
    envelope: dict[str, Any]
    aggregate_id: str | None = None


# ---------------------------------------------------------------------------
# SQLAlchemy model factory
# ---------------------------------------------------------------------------


class _OutboxBase(DeclarativeBase):
    """Dedicated declarative base for outbox tables.

    Kept separate from ``platform_config.database.Base`` so that adding
    an outbox to a service does not entangle the main metadata. Each
    call to :func:`make_outbox_model` registers a concrete mapped
    subclass on this base with its own schema + table name.
    """


#: One mapped class per outbox table. The declarative base's MetaData is
#: process-global, so mapping the same table twice raises; callers that ask
#: again get the class mapped the first time.
_OUTBOX_MODELS: dict[tuple[str, str], type[_OutboxBase]] = {}


def make_outbox_model(*, schema: str, tablename: str, class_name: str | None = None) -> type[_OutboxBase]:
    """Return a SQLAlchemy model class bound to the given outbox table.

    The shape MUST match the outbox tables in the baseline migration.
    Changing it here without a matching migration will surface as runtime
    errors at first insert. Calling it again for the same table returns the
    same class.
    """
    cached = _OUTBOX_MODELS.get((schema, tablename))
    if cached is not None:
        return cached
    cls_name = class_name or f"OutboxRow_{schema}_{tablename}"

    class _Row(_OutboxBase):
        __tablename__ = tablename
        __table_args__ = (
            Index(
                f"ix_{schema}_{tablename}_pending",
                "next_attempt_at",
                postgresql_where=text("status = 'pending'"),
            ),
            {"schema": schema},
        )

        id: Mapped[str] = mapped_column(
            UUID(as_uuid=False),
            primary_key=True,
            server_default=text("gen_random_uuid()"),
        )
        subject: Mapped[str] = mapped_column(nullable=False)
        event_type: Mapped[str] = mapped_column(nullable=False)
        aggregate_id: Mapped[str | None] = mapped_column(nullable=True)
        envelope: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
        created_at: Mapped[datetime] = mapped_column(
            DateTime(timezone=True),
            nullable=False,
            server_default=text("now()"),
        )
        status: Mapped[str] = mapped_column(nullable=False, server_default=text("'pending'"))
        attempt_count: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
        next_attempt_at: Mapped[datetime] = mapped_column(
            DateTime(timezone=True),
            nullable=False,
            server_default=text("now()"),
        )
        last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
        last_error: Mapped[str | None] = mapped_column(nullable=True)
        published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    _Row.__name__ = cls_name
    _Row.__qualname__ = cls_name
    _OUTBOX_MODELS[(schema, tablename)] = _Row
    return _Row


# ---------------------------------------------------------------------------
# Enqueue helper
# ---------------------------------------------------------------------------


def enqueue_events(
    session: AsyncSession,
    model: type[_OutboxBase],
    events: Iterable[OutboxEvent],
) -> None:
    """Insert *events* into the outbox table bound to *model*.

    MUST be called inside an active session that is part of the same
    transaction as the business state mutation. Does NOT commit — the
    caller's session.commit() provides the atomicity guarantee.

    The envelope is stored as a plain dict (serialisable to JSON); it
    should be the result of ``envelope.model_dump(mode="json")`` so the
    JSONB column round-trips cleanly through PostgreSQL.
    """
    for event in events:
        row = model(
            subject=event.subject,
            event_type=event.event_type,
            aggregate_id=event.aggregate_id,
            envelope=event.envelope,
        )
        session.add(row)


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OutboxDispatcherConfig:
    """Tunables for :class:`OutboxDispatcher`.

    * ``poll_interval_s`` — idle-loop sleep when nothing is pending.
      Drained batches continue back-to-back without sleeping.
    * ``batch_size`` — max rows per drain cycle. SKIP LOCKED lets
      multiple dispatcher replicas share the workload safely.
    * ``max_attempts`` — after this many failed publishes a row is
      moved to ``poison``. 10 at 2^n backoff = ~17 minutes of retry
      before poison, which is enough to survive typical NATS hiccups
      without holding a genuine poison row forever.
    * ``base_backoff_s`` / ``max_backoff_s`` — exponential backoff
      parameters. Jitter is ±20% applied at each retry.
    * ``backlog_sample_interval_s`` — minimum seconds between
      ``backlog_status`` samples. The sample is a small aggregate
      query but cheap is still cheap — sampling every single drain
      cycle adds up on a fast loop. The sample also feeds the
      prometheus gauges and any service-side backpressure gate.
    * ``backlog_age_threshold_s`` — rows pending for longer than this
      are flagged as "aged" in the metrics (``outbox_aged_pending_rows``).
      This is intentionally shorter than the poison threshold so the
      metric lights up well before a row is permanently lost.
    """

    poll_interval_s: float = 0.5
    batch_size: int = 64
    max_attempts: int = 10
    base_backoff_s: float = 1.0
    max_backoff_s: float = 60.0
    backlog_sample_interval_s: float = 5.0
    backlog_age_threshold_s: float = 60.0


class OutboxDispatcher:
    """Background worker that publishes pending outbox rows to NATS.

    Lifecycle: call :meth:`start` to launch a background task, and
    :meth:`stop` on shutdown to drain and cancel. :meth:`drain_once`
    runs one poll cycle synchronously and is the primary hook used in
    tests.

    Concurrency: uses ``SELECT ... FOR UPDATE SKIP LOCKED``, so several
    dispatcher replicas can run against the same outbox without
    duplicating publishes. Within one process we keep a single poll
    loop — adding parallelism here would multiply the NATS connection's
    publish fan-out without adding much throughput for typical event
    rates.
    """

    def __init__(
        self,
        *,
        model: type[_OutboxBase],
        bus: Any,
        config: OutboxDispatcherConfig | None = None,
        name: str | None = None,
    ) -> None:
        self._model = model
        self._bus = bus
        self._config = config or OutboxDispatcherConfig()
        self._name = name or f"{model.__table_args__[-1]['schema']}.{model.__tablename__}"
        self._task: asyncio.Task[None] | None = None
        self._running: bool = False
        # Latest backlog sample + when it was taken. Read by callers
        # (e.g. the a live execution service backpressure gate) via
        # :attr:`last_backlog` / :attr:`last_sample_at`. A ``None``
        # sample means the dispatcher hasn't yet run even once — the
        # gate should treat that as "unknown, fail-closed".
        self._last_backlog: OutboxBacklogStatus | None = None
        self._last_sample_at: datetime | None = None

    # -- Lifecycle ---------------------------------------------------------

    async def start(self) -> None:
        """Start the background drain loop. Idempotent."""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop(), name=f"outbox-dispatcher:{self._name}")
        logger.info(
            "outbox_dispatcher_started",
            dispatcher=self._name,
            poll_interval_s=self._config.poll_interval_s,
            batch_size=self._config.batch_size,
            max_attempts=self._config.max_attempts,
        )

    async def stop(self) -> None:
        """Signal the loop to exit and await its termination.

        After ``stop()`` the dispatcher can be restarted by calling
        :meth:`start` again. Any in-flight drain cycle is allowed to
        finish; we do NOT cancel mid-batch, which would leak row
        locks.
        """
        if not self._running:
            return
        self._running = False
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except TimeoutError:
                logger.warning(
                    "outbox_dispatcher_stop_timeout",
                    dispatcher=self._name,
                )
                self._task.cancel()
            self._task = None
        logger.info("outbox_dispatcher_stopped", dispatcher=self._name)

    @property
    def running(self) -> bool:
        return self._running

    @property
    def last_backlog(self) -> OutboxBacklogStatus | None:
        """Most recent backlog snapshot (``None`` until first sample)."""
        return self._last_backlog

    @property
    def last_sample_at(self) -> datetime | None:
        """When :attr:`last_backlog` was captured (``None`` until first sample)."""
        return self._last_sample_at

    def backlog_sample_is_stale(self, *, max_age_s: float) -> bool:
        """Return True iff the last sample is older than *max_age_s*.

        Callers use this to decide whether to trust the cached backlog
        for backpressure decisions: a stale sample means the dispatcher
        may be stuck, and a service should fail-closed (assume backlog
        is over-threshold) rather than allow traffic based on outdated
        numbers.

        Returns True when no sample has ever been taken.
        """
        if self._last_sample_at is None:
            return True
        age = (get_clock().now() - self._last_sample_at).total_seconds()
        return age > max_age_s

    # -- Main loop ---------------------------------------------------------

    async def _run_loop(self) -> None:
        """Poll loop. Runs until :meth:`stop` flips ``_running`` to False."""
        while self._running:
            try:
                published = await self.drain_once()
                # Opportunistically sample the backlog. The method
                # self-throttles via ``backlog_sample_interval_s`` so
                # calling it every loop iteration is cheap.
                await self._maybe_sample_backlog()
                if published == 0 and self._running:
                    await asyncio.sleep(self._config.poll_interval_s)
            except asyncio.CancelledError:
                break
            except Exception:
                # Never let a bug in the dispatcher kill the loop.
                # Back off briefly and try again.
                logger.exception("outbox_dispatcher_loop_error", dispatcher=self._name)
                await asyncio.sleep(self._config.poll_interval_s * 4)

    async def sample_backlog(self) -> OutboxBacklogStatus | None:
        """Take a fresh backlog snapshot + update metrics.

        Bypasses the sample-interval throttle — useful in tests that
        need a deterministic "what's the backlog RIGHT NOW?" reading.
        Returns the snapshot, or None if the sample query failed.
        """
        try:
            snapshot = await backlog_status(
                self._model,
                age_threshold_s=self._config.backlog_age_threshold_s,
            )
        except Exception as exc:  # noqa: BLE001 — sampling must not kill the loop
            logger.warning(
                "outbox_backlog_sample_failed",
                dispatcher=self._name,
                error=str(exc),
            )
            return None
        self._last_backlog = snapshot
        self._last_sample_at = get_clock().now()
        _update_backlog_metrics(self._name, snapshot)
        return snapshot

    async def _maybe_sample_backlog(self) -> None:
        """Update the cached backlog snapshot + Prometheus gauges.

        Throttled to ``backlog_sample_interval_s`` — every loop
        iteration could otherwise pile on an extra aggregate query
        against the outbox table when the dispatcher is draining flat
        out. Errors are logged but never raised: a failed sample must
        not stall the publish loop.
        """
        now = get_clock().now()
        if self._last_sample_at is not None:
            elapsed = (now - self._last_sample_at).total_seconds()
            if elapsed < self._config.backlog_sample_interval_s:
                return
        await self.sample_backlog()

    # -- Drain cycle -------------------------------------------------------

    async def drain_once(self) -> int:
        """Process one batch of pending rows.

        Returns the number of rows whose status changed during this
        cycle (either to ``published`` or ``poison``). Designed to be
        callable standalone so tests can drive the dispatcher
        synchronously against a known outbox state.
        """
        async with get_session() as session:
            rows = await self._claim_batch(session)
            if not rows:
                return 0

            changed = 0
            for row in rows:
                ok = await self._try_publish(row)
                now = get_clock().now()
                if ok:
                    row.status = OutboxStatus.PUBLISHED.value
                    row.published_at = now
                    row.last_attempt_at = now
                    row.attempt_count = row.attempt_count + 1
                    row.last_error = None
                    changed += 1
                    logger.debug(
                        "outbox_published",
                        dispatcher=self._name,
                        event_type=row.event_type,
                        subject=row.subject,
                        aggregate_id=row.aggregate_id,
                        attempt_count=row.attempt_count,
                    )
                else:
                    self._record_failure(row, now)
                    if row.status == OutboxStatus.POISON.value:
                        changed += 1
                        logger.error(
                            "outbox_poisoned",
                            dispatcher=self._name,
                            event_type=row.event_type,
                            subject=row.subject,
                            aggregate_id=row.aggregate_id,
                            attempt_count=row.attempt_count,
                            last_error=row.last_error,
                        )
                    else:
                        logger.warning(
                            "outbox_publish_failed_scheduled_retry",
                            dispatcher=self._name,
                            event_type=row.event_type,
                            subject=row.subject,
                            aggregate_id=row.aggregate_id,
                            attempt_count=row.attempt_count,
                            next_attempt_at=row.next_attempt_at.isoformat(),
                            last_error=row.last_error,
                        )
            return changed

    # -- Internals ---------------------------------------------------------

    async def _claim_batch(self, session: AsyncSession) -> list[Any]:
        """Grab a batch of pending rows, locking them for this tx.

        ``SKIP LOCKED`` means other dispatcher processes pick up
        different rows — safe for horizontal scaling. The returned
        rows are locked for the remainder of the transaction; we
        commit when the ``async with get_session()`` exits, so the
        lock is held only for the duration of this drain cycle.
        """
        now = get_clock().now()
        stmt = (
            select(self._model)
            .where(
                self._model.status == OutboxStatus.PENDING.value,  # type: ignore[attr-defined]
                self._model.next_attempt_at <= now,  # type: ignore[attr-defined]
            )
            .order_by(self._model.created_at, self._model.id)  # type: ignore[attr-defined]
            .limit(self._config.batch_size)
            .with_for_update(skip_locked=True)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def _try_publish(self, row: Any) -> bool:
        """Publish one row's envelope to NATS. Returns ``True`` on success."""
        try:
            await self._bus.publish(row.subject, row.envelope)
            return True
        except Exception as exc:  # noqa: BLE001 — explicit: we want to
            # record ANY publish error and let the retry/poison logic
            # decide. Letting this propagate would kill the drain
            # batch and leave sibling rows stuck with FOR UPDATE locks
            # until rollback.
            row.last_error = str(exc)[:1000]
            return False

    def _record_failure(self, row: Any, now: datetime) -> None:
        """Advance a failed row's attempt state + backoff.

        After ``max_attempts`` we flip to poison, which the claim
        query excludes (``status == 'pending'``). The row stays in the
        table for triage rather than being deleted.
        """
        attempt = row.attempt_count + 1
        row.attempt_count = attempt
        row.last_attempt_at = now
        if attempt >= self._config.max_attempts:
            row.status = OutboxStatus.POISON.value
            return
        # Exponential backoff with ±20% jitter, capped. We respect the
        # caller's ``base_backoff_s`` verbatim — including sub-millisecond
        # values chosen by tests. The only floor is 0s (jitter can never
        # go below 0.8 * delay for delay > 0, but we clamp defensively).
        delay = min(
            self._config.max_backoff_s,
            self._config.base_backoff_s * (2 ** (attempt - 1)),
        )
        jittered = delay * (1.0 + random.uniform(-0.2, 0.2))
        row.next_attempt_at = now + timedelta(seconds=max(0.0, jittered))


# ---------------------------------------------------------------------------
# Testing aids
# ---------------------------------------------------------------------------


async def count_rows(model: type[_OutboxBase]) -> dict[str, int]:
    """Return row counts grouped by status. Useful in tests/ops probes.

    Safe to call from anywhere the platform session factory is
    initialised; opens a short read-only session.
    """
    from sqlalchemy import func

    async with get_session() as session:
        result = await session.execute(
            select(model.status, func.count()).group_by(model.status)  # type: ignore[attr-defined]
        )
        return {row[0]: row[1] for row in result.all()}


@dataclass(frozen=True)
class OutboxBacklogStatus:
    """Snapshot of the outbox's pending / aged / poison counts.

    Single-query surface so callers — the dispatcher's metric-sampling
    path and any service that wants to gate on backlog health — don't
    each reinvent the grouping.
    """

    pending: int
    aged_pending: int
    poison: int
    oldest_pending_age_s: float  # 0.0 if nothing is pending
    age_threshold_s: float


async def backlog_status(
    model: type[_OutboxBase],
    *,
    age_threshold_s: float = 60.0,
) -> OutboxBacklogStatus:
    """Summarise the outbox backlog in a single round trip.

    This is the hot-path observation used by both metrics sampling and
    service-side backpressure gating. Three queries would give the
    same result, but the numbers in each should be read at the same
    wall-clock moment — one transaction is the only way to guarantee
    consistency.

    ``age_threshold_s`` controls what counts as an "aged" pending row.
    Anything older than this is flagged into ``aged_pending``. It's a
    label on the metric so operators can change the threshold at the
    prometheus layer without redeploying.
    """
    from sqlalchemy import func

    now = get_clock().now()
    threshold_ts = now - timedelta(seconds=age_threshold_s)

    async with get_session() as session:
        # Count by status in one query — one grouped aggregate is
        # cheaper than three separate WHERE-equals queries.
        by_status = {
            row[0]: row[1]
            for row in (
                await session.execute(
                    select(
                        model.status,  # type: ignore[attr-defined]
                        func.count(),
                    ).group_by(
                        model.status  # type: ignore[attr-defined]
                    )
                )
            ).all()
        }

        aged = (
            await session.execute(
                select(func.count())
                .select_from(model)
                .where(
                    model.status == OutboxStatus.PENDING.value,  # type: ignore[attr-defined]
                    model.created_at < threshold_ts,  # type: ignore[attr-defined]
                )
            )
        ).scalar_one()

        # Oldest pending created_at; None if nothing pending.
        oldest = (
            await session.execute(
                select(func.min(model.created_at)).where(  # type: ignore[attr-defined]
                    model.status == OutboxStatus.PENDING.value  # type: ignore[attr-defined]
                )
            )
        ).scalar_one()

    pending_count = int(by_status.get(OutboxStatus.PENDING.value, 0))
    poison_count = int(by_status.get(OutboxStatus.POISON.value, 0))
    # Postgres returns tz-aware timestamps for timestamptz columns so
    # the subtraction works directly. Floor at 0 defensively — clock
    # skew on the DB host would otherwise produce a negative age.
    oldest_age_s = 0.0 if oldest is None else max(0.0, (now - oldest).total_seconds())

    return OutboxBacklogStatus(
        pending=pending_count,
        aged_pending=int(aged),
        poison=poison_count,
        oldest_pending_age_s=oldest_age_s,
        age_threshold_s=age_threshold_s,
    )


# ---------------------------------------------------------------------------
# Metric bridge
# ---------------------------------------------------------------------------
#
# Kept as a tiny private helper with a local import so that importing
# this module does not pull in ``platform_observability.metrics`` (and
# therefore the prometheus_client registry) until a dispatcher actually
# samples. Tests that construct an ``OutboxEvent`` never pay that cost.


def _update_backlog_metrics(dispatcher_name: str, snapshot: OutboxBacklogStatus) -> None:
    """Push a backlog snapshot into the Prometheus gauges.

    Intentionally tolerates an import failure — the platform
    observability package is a dependency in every real service but a
    stripped-down test harness may not have it registered. In that
    case the dispatcher still functions; operators just don't get the
    gauges. A warning is logged so the absence is visible.
    """
    try:
        from platform_observability.metrics import (
            outbox_aged_pending_rows,
            outbox_oldest_pending_age_seconds,
            outbox_pending_rows,
            outbox_poison_rows,
        )
    except Exception as exc:  # noqa: BLE001 — metrics are best-effort
        logger.warning(
            "outbox_backlog_metrics_unavailable",
            dispatcher=dispatcher_name,
            error=str(exc),
        )
        return

    outbox_pending_rows.labels(dispatcher=dispatcher_name).set(snapshot.pending)
    outbox_aged_pending_rows.labels(
        dispatcher=dispatcher_name,
        age_threshold_s=str(int(snapshot.age_threshold_s)),
    ).set(snapshot.aged_pending)
    outbox_oldest_pending_age_seconds.labels(dispatcher=dispatcher_name).set(snapshot.oldest_pending_age_s)
    outbox_poison_rows.labels(dispatcher=dispatcher_name).set(snapshot.poison)


__all__ = [
    "OutboxBacklogStatus",
    "OutboxDispatcher",
    "OutboxDispatcherConfig",
    "OutboxEvent",
    "OutboxStatus",
    "backlog_status",
    "count_rows",
    "enqueue_events",
    "make_outbox_model",
]
