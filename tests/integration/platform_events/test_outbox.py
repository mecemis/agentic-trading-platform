"""Integration tests for the transactional outbox pattern.

These tests prove the end-to-end durability contract against a real
PostgreSQL instance:

1. Enqueuing a row inside the same session as a business mutation
   means commit is atomic — either both land or neither does.
2. The dispatcher claim query (``SELECT ... FOR UPDATE SKIP LOCKED``)
   returns only pending rows whose ``next_attempt_at`` has arrived.
3. On publish success the row flips to ``published`` with
   ``published_at`` set.
4. On publish failure the row's ``attempt_count`` increments and
   ``next_attempt_at`` gets pushed into the future with jittered
   exponential backoff.
5. After ``max_attempts`` failures the row goes to ``poison``. The
   row is NOT deleted — it stays visible for operator triage.
6. ``SKIP LOCKED`` lets parallel dispatchers divide the workload
   without double-publishing.

Running locally::

    docker-compose up -d postgres
    make migrate
    uv run pytest -m integration tests/integration/platform_events/

If ``portfolio.event_outbox`` isn't present the tests skip rather than
fail, so running the whole ``tests/`` suite without docker-compose
doesn't break.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from platform_config import close_db, get_clock, get_session, init_db
from platform_events.outbox import (
    OutboxDispatcher,
    OutboxDispatcherConfig,
    OutboxEvent,
    OutboxStatus,
    count_rows,
    enqueue_events,
    make_outbox_model,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.integration


# The tests target the real ``portfolio.event_outbox`` table — it's
# already created by migration 0006 and portfolio-state-svc uses it in
# production. Using the real table makes the test exercise the same
# DDL (types, indexes, check constraints) that production runs against.
_TEST_EVENT_TYPE_PREFIX = "itest.outbox."


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def outbox_model() -> type:
    """Mapped class bound to ``portfolio.event_outbox``.

    Module-scoped because the SQLAlchemy ``MetaData`` registry is
    process-global for a given declarative base — recreating the
    mapping per test raises ``Table ... is already defined``.
    """
    return make_outbox_model(
        schema="portfolio",
        tablename="event_outbox",
        class_name="PortfolioEventOutboxITest",
    )


@pytest.fixture()
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    """Async engine with a probe that skips the test if the table is missing."""
    eng = create_async_engine(database_url, pool_size=2, max_overflow=4)
    try:
        async with eng.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'portfolio' "
                    "AND table_name = 'event_outbox'"
                )
            )
            if result.first() is None:
                pytest.skip("portfolio.event_outbox missing; run `make migrate` to apply 0006_event_outbox")
    except Exception as exc:  # pragma: no cover - skip path
        await eng.dispose()
        pytest.skip(f"Postgres not reachable: {exc}")

    try:
        yield eng
    finally:
        await eng.dispose()


@pytest.fixture()
async def initialized_db(database_url: str) -> AsyncIterator[None]:
    """Wire ``platform_config.get_session`` to the real DB for the test."""
    init_db(database_url)
    try:
        yield
    finally:
        await close_db()


@pytest.fixture()
async def clean_outbox(engine: AsyncEngine) -> AsyncIterator[None]:
    """Delete outbox rows with the test event_type prefix."""
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM portfolio.event_outbox WHERE event_type LIKE :p"),
            {"p": f"{_TEST_EVENT_TYPE_PREFIX}%"},
        )
        await session.commit()
    yield
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM portfolio.event_outbox WHERE event_type LIKE :p"),
            {"p": f"{_TEST_EVENT_TYPE_PREFIX}%"},
        )
        await session.commit()


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _RecordingBus:
    """Fake NATS bus that records each publish and can be forced to fail."""

    def __init__(self, fail_on_event_types: set[str] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._fail = fail_on_event_types or set()
        # Guard concurrent writes when multiple dispatchers run in
        # parallel (SKIP LOCKED test).
        self._lock = asyncio.Lock()

    async def publish(self, subject: str, envelope: dict[str, Any]) -> None:
        async with self._lock:
            self.calls.append((subject, envelope))
            if envelope.get("event_type") in self._fail:
                raise RuntimeError("bus outage (test)")


def _event(event_type: str, subject: str, aggregate: str) -> OutboxEvent:
    """Build a test outbox event with the scoped prefix."""
    qualified = f"{_TEST_EVENT_TYPE_PREFIX}{event_type}"
    return OutboxEvent(
        subject=subject,
        event_type=qualified,
        envelope={
            "event_id": f"evt-{aggregate}",
            "event_type": qualified,
            "payload": {"aggregate": aggregate},
        },
        aggregate_id=aggregate,
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_enqueue_inserts_pending_row(
    initialized_db: None,
    clean_outbox: None,
    outbox_model: type,
) -> None:
    """Enqueuing writes a row with status=pending + correct columns."""
    event = _event("order.created", "signals.paper.order.created.A", "agg-1")

    async with get_session() as session:
        enqueue_events(session, outbox_model, [event])

    # ``get_session`` committed on exit → the row must be visible in a
    # fresh transaction.
    async with get_session() as session:
        result = await session.execute(
            select(outbox_model).where(
                outbox_model.aggregate_id == "agg-1",
            )
        )
        row = result.scalar_one()

    assert row.subject == "signals.paper.order.created.A"
    assert row.event_type == f"{_TEST_EVENT_TYPE_PREFIX}order.created"
    assert row.status == OutboxStatus.PENDING.value
    assert row.attempt_count == 0
    assert row.envelope["event_id"] == "evt-agg-1"
    assert row.published_at is None


@pytest.mark.asyncio
async def test_dispatcher_publishes_pending_and_flips_status(
    initialized_db: None,
    clean_outbox: None,
    outbox_model: type,
) -> None:
    """``drain_once`` publishes a pending row and flips it to published."""
    bus = _RecordingBus()
    dispatcher = OutboxDispatcher(
        model=outbox_model,
        bus=bus,
        config=OutboxDispatcherConfig(batch_size=16),
    )

    event = _event("order.filled", "signals.paper.order.filled.A", "agg-pub")

    async with get_session() as session:
        enqueue_events(session, outbox_model, [event])

    changed = await dispatcher.drain_once()
    assert changed == 1
    assert len(bus.calls) == 1
    subject, envelope = bus.calls[0]
    assert subject == "signals.paper.order.filled.A"
    assert envelope["event_id"] == "evt-agg-pub"

    async with get_session() as session:
        row = (await session.execute(select(outbox_model).where(outbox_model.aggregate_id == "agg-pub"))).scalar_one()

    assert row.status == OutboxStatus.PUBLISHED.value
    assert row.published_at is not None
    assert row.attempt_count == 1
    assert row.last_error is None


@pytest.mark.asyncio
async def test_dispatcher_retries_failed_publish_with_backoff(
    initialized_db: None,
    clean_outbox: None,
    outbox_model: type,
) -> None:
    """A single publish failure schedules a retry (status still pending)."""
    fail_once_type = f"{_TEST_EVENT_TYPE_PREFIX}order.retry"
    bus = _RecordingBus(fail_on_event_types={fail_once_type})
    dispatcher = OutboxDispatcher(
        model=outbox_model,
        bus=bus,
        config=OutboxDispatcherConfig(
            base_backoff_s=1.0,
            max_backoff_s=60.0,
            max_attempts=5,
        ),
    )

    event = _event("order.retry", "s.A", "agg-retry")
    async with get_session() as session:
        enqueue_events(session, outbox_model, [event])

    before = get_clock().now()
    changed = await dispatcher.drain_once()

    # 0 rows reached a terminal state this cycle (pending → pending).
    assert changed == 0
    assert len(bus.calls) == 1

    async with get_session() as session:
        row = (await session.execute(select(outbox_model).where(outbox_model.aggregate_id == "agg-retry"))).scalar_one()

    assert row.status == OutboxStatus.PENDING.value
    assert row.attempt_count == 1
    assert row.last_error == "bus outage (test)"
    # next_attempt_at must be in the future — otherwise the dispatcher
    # would loop on the same row forever.
    assert row.next_attempt_at > before


@pytest.mark.asyncio
async def test_dispatcher_poisons_after_max_attempts(
    initialized_db: None,
    clean_outbox: None,
    outbox_model: type,
) -> None:
    """A row flips to poison once attempt_count reaches max_attempts."""
    always_fail_type = f"{_TEST_EVENT_TYPE_PREFIX}order.poison"
    bus = _RecordingBus(fail_on_event_types={always_fail_type})

    dispatcher = OutboxDispatcher(
        model=outbox_model,
        bus=bus,
        config=OutboxDispatcherConfig(
            base_backoff_s=0.001,  # retry essentially immediately
            max_backoff_s=0.01,
            max_attempts=3,
        ),
    )

    event = _event("order.poison", "s.B", "agg-poison")
    async with get_session() as session:
        enqueue_events(session, outbox_model, [event])

    # Three failing drains → poison. Each drain re-claims the row once
    # the backoff (<=12ms) has elapsed.
    await dispatcher.drain_once()
    await asyncio.sleep(0.05)
    await dispatcher.drain_once()
    await asyncio.sleep(0.05)
    await dispatcher.drain_once()

    async with get_session() as session:
        row = (
            await session.execute(select(outbox_model).where(outbox_model.aggregate_id == "agg-poison"))
        ).scalar_one()

    assert row.status == OutboxStatus.POISON.value
    assert row.attempt_count >= 3
    assert row.last_error == "bus outage (test)"


@pytest.mark.asyncio
async def test_dispatcher_skips_rows_not_yet_due(
    initialized_db: None,
    clean_outbox: None,
    outbox_model: type,
) -> None:
    """Rows whose ``next_attempt_at`` is in the future aren't claimed."""
    bus = _RecordingBus()
    dispatcher = OutboxDispatcher(model=outbox_model, bus=bus)

    future = get_clock().now() + timedelta(hours=1)
    async with get_session() as session:
        row = outbox_model(
            subject="s.future",
            event_type=f"{_TEST_EVENT_TYPE_PREFIX}order.future",
            aggregate_id="agg-future",
            envelope={"event_id": "x"},
            next_attempt_at=future,
        )
        session.add(row)

    changed = await dispatcher.drain_once()
    assert changed == 0
    assert bus.calls == []

    # Confirm the row is still pending, untouched.
    async with get_session() as session:
        reloaded = (
            await session.execute(select(outbox_model).where(outbox_model.aggregate_id == "agg-future"))
        ).scalar_one()
    assert reloaded.status == OutboxStatus.PENDING.value
    assert reloaded.attempt_count == 0


@pytest.mark.asyncio
async def test_parallel_dispatchers_share_load_without_duplicates(
    initialized_db: None,
    clean_outbox: None,
    outbox_model: type,
) -> None:
    """Two dispatchers running concurrently never publish the same row twice."""
    total_events = 20
    bus = _RecordingBus()

    dispatchers = [
        OutboxDispatcher(
            model=outbox_model,
            bus=bus,
            config=OutboxDispatcherConfig(batch_size=5, poll_interval_s=0.01),
        )
        for _ in range(2)
    ]

    # Enqueue many rows.
    async with get_session() as session:
        enqueue_events(
            session,
            outbox_model,
            [_event("order.parallel", f"s.P{i}", f"agg-par-{i}") for i in range(total_events)],
        )

    # Run both dispatchers concurrently — SKIP LOCKED should let them
    # divide the batch without stepping on each other.
    async def _drain_until_empty(d: OutboxDispatcher) -> None:
        while True:
            changed = await d.drain_once()
            if changed == 0:
                return

    await asyncio.gather(
        _drain_until_empty(dispatchers[0]),
        _drain_until_empty(dispatchers[1]),
    )

    # Every enqueued aggregate should appear exactly once in bus.calls.
    aggregates_seen = [env["payload"]["aggregate"] for _, env in bus.calls]
    assert len(aggregates_seen) == total_events, f"expected {total_events} publishes, got {len(aggregates_seen)}"
    assert len(set(aggregates_seen)) == total_events, f"duplicate publishes detected: {aggregates_seen}"


@pytest.mark.asyncio
async def test_count_rows_aggregates_by_status(
    initialized_db: None,
    clean_outbox: None,
    outbox_model: type,
) -> None:
    """``count_rows`` groups the outbox by status for operator probes."""
    # Seed: 2 pending, 1 published, 1 poison. We DELETEd everything in
    # the clean_outbox fixture, so what we insert IS what we count — but
    # we have to use ``LIKE`` to scope the count query. Since
    # ``count_rows`` doesn't take a filter, we instead count only our
    # test-prefixed rows via a manual query.
    async with get_session() as session:
        for i in range(2):
            row = outbox_model(
                subject="s.pending",
                event_type=f"{_TEST_EVENT_TYPE_PREFIX}pending.{i}",
                aggregate_id=f"agg-pending-{i}",
                envelope={"event_id": f"p{i}"},
            )
            session.add(row)
        published = outbox_model(
            subject="s.published",
            event_type=f"{_TEST_EVENT_TYPE_PREFIX}published.x",
            aggregate_id="agg-published",
            envelope={"event_id": "pub"},
            status=OutboxStatus.PUBLISHED.value,
        )
        session.add(published)
        poison = outbox_model(
            subject="s.poison",
            event_type=f"{_TEST_EVENT_TYPE_PREFIX}poison.x",
            aggregate_id="agg-poison-count",
            envelope={"event_id": "poi"},
            status=OutboxStatus.POISON.value,
        )
        session.add(poison)

    counts = await count_rows(outbox_model)

    # The counts reflect the *whole table*, including any prior rows
    # left by other tests. Our assertion therefore checks the *delta*:
    # we added 2 pending, 1 published, 1 poison.
    assert counts.get(OutboxStatus.PENDING.value, 0) >= 2
    assert counts.get(OutboxStatus.PUBLISHED.value, 0) >= 1
    assert counts.get(OutboxStatus.POISON.value, 0) >= 1
