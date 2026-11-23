"""Unit tests for the shared ``platform_events.outbox`` library.

These tests cover the *pure* parts of the outbox pattern (dataclasses,
backoff math, failure accounting) without requiring PostgreSQL. The
DB-bound behaviour — ``SELECT ... FOR UPDATE SKIP LOCKED``, JSONB
round-trip, concurrent dispatchers — is exercised by the integration
suite at ``tests/integration/platform_events/test_outbox.py``.

Why split it this way:
    * The outbox's correctness boils down to (a) row-state
      transitions and (b) a Postgres claim query. (b) can only be
      meaningfully tested against Postgres; (a) can and should be
      tested in isolation so we don't make the unit suite depend on
      docker-compose.
"""

from __future__ import annotations

import itertools
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from platform_events.outbox import (
    OutboxDispatcher,
    OutboxDispatcherConfig,
    OutboxEvent,
    OutboxStatus,
    make_outbox_model,
)

# SQLAlchemy's MetaData is a process-global (per declarative base), so
# two calls to ``make_outbox_model`` with the same (schema, tablename)
# clash. Tests use a monotonically-increasing suffix so each test owns
# its own mapped class.
_MODEL_SEQ = itertools.count()


def _unique_model(purpose: str) -> type:
    """Build a throwaway outbox model with a globally-unique table name."""
    idx = next(_MODEL_SEQ)
    return make_outbox_model(
        schema="trading",
        tablename=f"fake_{purpose}_{idx}",
        class_name=f"Fake_{purpose}_{idx}",
    )


# ---------------------------------------------------------------------------
# OutboxEvent
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestOutboxEvent:
    """``OutboxEvent`` is the producer-side DTO."""

    def test_construct_with_defaults(self) -> None:
        evt = OutboxEvent(
            subject="signals.paper.order.filled.BTCUSDT",
            event_type="order.filled",
            envelope={"event_id": "abc"},
        )
        assert evt.subject == "signals.paper.order.filled.BTCUSDT"
        assert evt.event_type == "order.filled"
        assert evt.envelope == {"event_id": "abc"}
        # aggregate_id is optional
        assert evt.aggregate_id is None

    def test_is_frozen(self) -> None:
        """Immutable — prevents accidental mutation after enqueue."""
        evt = OutboxEvent(
            subject="s",
            event_type="t",
            envelope={},
        )
        with pytest.raises(FrozenInstanceError):
            evt.subject = "other"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# OutboxStatus
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestOutboxStatus:
    """Status values must match the DB check constraint."""

    def test_values(self) -> None:
        # These MUST match the `CHECK (status IN (...))` in migration 0006.
        assert OutboxStatus.PENDING.value == "pending"
        assert OutboxStatus.PUBLISHED.value == "published"
        assert OutboxStatus.POISON.value == "poison"

    def test_str_enum(self) -> None:
        # The dispatcher compares raw strings against .value — make sure
        # the enum is str-compatible so future code using bare strings
        # doesn't diverge silently.
        assert str(OutboxStatus.PENDING.value) == "pending"


# ---------------------------------------------------------------------------
# make_outbox_model
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMakeOutboxModel:
    """Factory should produce distinct schema-bound mapped classes."""

    def test_schema_and_tablename(self) -> None:
        idx = next(_MODEL_SEQ)
        model = make_outbox_model(
            schema="trading",
            tablename=f"paper_event_outbox_unit_{idx}",
            class_name=f"TradingOutboxUnit_{idx}",
        )
        assert model.__tablename__ == f"paper_event_outbox_unit_{idx}"
        # __table_args__ stores the schema dict as its last element.
        assert model.__table_args__[-1] == {"schema": "trading"}

    def test_distinct_classes(self) -> None:
        """Two calls produce two distinct mapped classes."""
        a_idx = next(_MODEL_SEQ)
        b_idx = next(_MODEL_SEQ)
        model_a = make_outbox_model(schema="s1", tablename=f"t1_unit_{a_idx}", class_name=f"OutboxA_{a_idx}")
        model_b = make_outbox_model(schema="s2", tablename=f"t2_unit_{b_idx}", class_name=f"OutboxB_{b_idx}")
        assert model_a is not model_b
        assert model_a.__tablename__ != model_b.__tablename__

    def test_default_class_name(self) -> None:
        idx = next(_MODEL_SEQ)
        model = make_outbox_model(schema="s3", tablename=f"t3_unit_{idx}")
        # The factory derives a readable default so stack traces and
        # SQLAlchemy logs don't all show ``_Row``.
        assert "s3" in model.__name__
        assert f"t3_unit_{idx}" in model.__name__


# ---------------------------------------------------------------------------
# Dispatcher backoff + failure accounting
# ---------------------------------------------------------------------------


def _fake_row(
    *,
    attempt_count: int = 0,
    status: str = "pending",
    next_attempt_at: datetime | None = None,
) -> SimpleNamespace:
    """Build a mock outbox row that walks+quacks like a mapped instance.

    ``_record_failure`` only reaches for plain attribute access —
    ``.attempt_count``, ``.last_attempt_at``, ``.last_error``,
    ``.status``, ``.next_attempt_at`` — so SimpleNamespace is a
    faithful stand-in.
    """
    return SimpleNamespace(
        attempt_count=attempt_count,
        last_attempt_at=None,
        last_error="boom",
        status=status,
        next_attempt_at=next_attempt_at or datetime(2026, 4, 19, 12, 0, 0, tzinfo=UTC),
    )


@pytest.mark.unit
class TestDispatcherFailureHandling:
    """``_record_failure`` drives retry/poison without touching the DB."""

    def _build(self, **cfg_overrides: Any) -> OutboxDispatcher:
        cfg = OutboxDispatcherConfig(**cfg_overrides)
        # Any object is fine here — this test exercises the failure
        # bookkeeping, never calls the bus.
        bus = SimpleNamespace(publish=None)
        # We do need a real model so __table_args__ exists, but no
        # sessions are opened.
        model = _unique_model("backoff")
        return OutboxDispatcher(model=model, bus=bus, config=cfg)

    def test_first_failure_increments_attempt_and_schedules_retry(self) -> None:
        dispatcher = self._build(max_attempts=5, base_backoff_s=2.0, max_backoff_s=60.0)
        row = _fake_row(attempt_count=0)
        now = datetime(2026, 4, 19, 12, 0, 0, tzinfo=UTC)

        dispatcher._record_failure(row, now)

        assert row.attempt_count == 1
        assert row.status == "pending"  # still retryable
        assert row.last_attempt_at == now
        # Backoff range: 2.0 ± 20% jitter (= 1.6..2.4s) after attempt 1.
        delta = row.next_attempt_at - now
        assert timedelta(seconds=1.5) <= delta <= timedelta(seconds=2.5)

    def test_backoff_grows_exponentially(self) -> None:
        dispatcher = self._build(max_attempts=20, base_backoff_s=1.0, max_backoff_s=60.0)
        row = _fake_row(attempt_count=3)  # about to become attempt #4
        now = datetime(2026, 4, 19, 12, 0, 0, tzinfo=UTC)

        dispatcher._record_failure(row, now)

        assert row.attempt_count == 4
        # attempt 4 => base * 2^(4-1) = 8.0s, ±20% jitter = 6.4..9.6s
        delta = row.next_attempt_at - now
        assert timedelta(seconds=6.0) <= delta <= timedelta(seconds=10.0)

    def test_backoff_is_capped_at_max(self) -> None:
        dispatcher = self._build(max_attempts=50, base_backoff_s=1.0, max_backoff_s=30.0)
        row = _fake_row(attempt_count=20)  # 2^20 * 1s would be huge
        now = datetime(2026, 4, 19, 12, 0, 0, tzinfo=UTC)

        dispatcher._record_failure(row, now)

        delta = row.next_attempt_at - now
        # capped at 30s * 1.2 worst-case jitter
        assert delta <= timedelta(seconds=30 * 1.2 + 0.5)

    def test_poison_at_max_attempts(self) -> None:
        dispatcher = self._build(max_attempts=3)
        # attempt_count=2 → after failure becomes 3 → poison
        row = _fake_row(attempt_count=2)
        now = datetime(2026, 4, 19, 12, 0, 0, tzinfo=UTC)

        dispatcher._record_failure(row, now)

        assert row.attempt_count == 3
        assert row.status == OutboxStatus.POISON.value

    def test_poison_is_sticky_after_further_failures(self) -> None:
        """Once poisoned, the status stays poison — backoff is irrelevant.

        The claim query excludes poison rows, so in practice
        ``_record_failure`` wouldn't be called again, but we belt-and-
        braces it here: the method must not re-animate a poison row.
        """
        dispatcher = self._build(max_attempts=3)
        row = _fake_row(attempt_count=3, status=OutboxStatus.POISON.value)
        now = datetime(2026, 4, 19, 12, 0, 0, tzinfo=UTC)

        dispatcher._record_failure(row, now)

        assert row.status == OutboxStatus.POISON.value


# ---------------------------------------------------------------------------
# Dispatcher publish success path
# ---------------------------------------------------------------------------


class _RecordingBus:
    """Minimal fake NATS bus for ``_try_publish`` tests.

    Optionally raises on the nth call to exercise the failure branch.
    """

    def __init__(self, fail_on: set[int] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._fail_on = fail_on or set()

    async def publish(self, subject: str, envelope: dict[str, Any]) -> None:
        self.calls.append((subject, envelope))
        if len(self.calls) in self._fail_on:
            raise RuntimeError("bus outage")


@pytest.mark.unit
class TestDispatcherPublish:
    """`_try_publish` returns True/False without leaking exceptions."""

    def _build(self, bus: Any) -> OutboxDispatcher:
        model = _unique_model("publish")
        return OutboxDispatcher(model=model, bus=bus)

    @pytest.mark.asyncio
    async def test_successful_publish_returns_true(self) -> None:
        bus = _RecordingBus()
        dispatcher = self._build(bus)
        row = SimpleNamespace(
            subject="signals.paper.order.filled.BTCUSDT",
            envelope={"event_id": "abc", "event_type": "order.filled"},
            last_error=None,
        )

        ok = await dispatcher._try_publish(row)

        assert ok is True
        assert bus.calls == [
            (
                "signals.paper.order.filled.BTCUSDT",
                {"event_id": "abc", "event_type": "order.filled"},
            )
        ]

    @pytest.mark.asyncio
    async def test_failed_publish_returns_false_and_records_error(self) -> None:
        bus = _RecordingBus(fail_on={1})
        dispatcher = self._build(bus)
        row = SimpleNamespace(
            subject="s",
            envelope={"event_id": "x"},
            last_error=None,
        )

        ok = await dispatcher._try_publish(row)

        assert ok is False
        # Error is truncated but present — 1000-char cap means short
        # strings round-trip cleanly.
        assert row.last_error == "bus outage"

    @pytest.mark.asyncio
    async def test_publish_error_does_not_propagate(self) -> None:
        """A broker explosion must never kill the drain batch."""
        bus = _RecordingBus(fail_on={1})
        dispatcher = self._build(bus)
        row = SimpleNamespace(subject="s", envelope={}, last_error=None)

        # Should NOT raise — if it did, sibling rows in the batch would
        # be stuck holding SELECT FOR UPDATE locks.
        ok = await dispatcher._try_publish(row)
        assert ok is False


# ---------------------------------------------------------------------------
# Dispatcher lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestDispatcherLifecycle:
    """start/stop are idempotent and don't require a bus at construction."""

    @pytest.mark.asyncio
    async def test_start_twice_is_noop(self) -> None:
        """Calling ``start()`` a second time must not spawn a duplicate task."""
        model = _unique_model("lifecycle")

        class _NoopBus:
            async def publish(self, *_: Any, **__: Any) -> None:  # pragma: no cover
                raise AssertionError("bus should not be invoked — no DB is initialised")

        dispatcher = OutboxDispatcher(
            model=model,
            bus=_NoopBus(),
            config=OutboxDispatcherConfig(poll_interval_s=3600),  # very slow loop
        )

        await dispatcher.start()
        task_a = dispatcher._task
        await dispatcher.start()  # second call
        task_b = dispatcher._task

        assert task_a is task_b
        assert dispatcher.running is True

        await dispatcher.stop()
        assert dispatcher.running is False

    @pytest.mark.asyncio
    async def test_stop_without_start_is_noop(self) -> None:
        model = _unique_model("stop")
        dispatcher = OutboxDispatcher(model=model, bus=object())
        # Should NOT raise
        await dispatcher.stop()
        assert dispatcher.running is False


# ---------------------------------------------------------------------------
# Dispatcher backlog sampling + staleness
# ---------------------------------------------------------------------------
#
# These tests cover the sampling state machine (throttle window,
# stale-after, cached snapshot visibility) WITHOUT spinning up a DB.
# The ``backlog_status`` module-level function is the DB boundary —
# we monkeypatch it to a pure in-memory stub that returns a canned
# snapshot so we can drive ``sample_backlog`` / ``_maybe_sample_backlog``
# deterministically.


@pytest.mark.unit
class TestDispatcherBacklogSampling:
    """Backlog sampling is the observability + backpressure feed.

    Three guarantees the sampling layer makes:

    1. Until the first sample completes, the backlog is "unknown" —
       :attr:`last_backlog` is None and
       :meth:`backlog_sample_is_stale` reports True. Callers treat
       this as fail-closed.
    2. The throttle honours ``backlog_sample_interval_s``: hammering
       ``_maybe_sample_backlog`` in a tight loop never exceeds the
       configured sample rate.
    3. ``sample_backlog`` ignores the throttle. Tests that need a
       "give me the backlog right now" reading can always get one.
    """

    def _build(
        self,
        *,
        sample_interval_s: float = 5.0,
        age_threshold_s: float = 60.0,
    ) -> OutboxDispatcher:
        model = _unique_model("sampling")
        cfg = OutboxDispatcherConfig(
            backlog_sample_interval_s=sample_interval_s,
            backlog_age_threshold_s=age_threshold_s,
        )
        return OutboxDispatcher(model=model, bus=object(), config=cfg)

    def test_no_sample_yet_is_stale(self) -> None:
        """Fresh dispatcher hasn't run a sample; callers must fail-closed."""
        dispatcher = self._build()

        assert dispatcher.last_backlog is None
        assert dispatcher.last_sample_at is None
        assert dispatcher.backlog_sample_is_stale(max_age_s=1.0) is True

    @pytest.mark.asyncio
    async def test_sample_backlog_bypasses_throttle(self, monkeypatch) -> None:
        """Every call to ``sample_backlog`` must refresh the snapshot."""
        from platform_events import outbox as outbox_mod
        from platform_events.outbox import OutboxBacklogStatus

        calls: list[float] = []

        async def _fake(model: Any, *, age_threshold_s: float = 60.0) -> OutboxBacklogStatus:
            calls.append(age_threshold_s)
            return OutboxBacklogStatus(
                pending=len(calls),
                aged_pending=0,
                poison=0,
                oldest_pending_age_s=0.0,
                age_threshold_s=age_threshold_s,
            )

        # Stub out _update_backlog_metrics so we don't bring the
        # prometheus_client registry into a unit test.
        monkeypatch.setattr(outbox_mod, "backlog_status", _fake)
        monkeypatch.setattr(outbox_mod, "_update_backlog_metrics", lambda _n, _s: None)

        dispatcher = self._build(sample_interval_s=3600.0)

        snap1 = await dispatcher.sample_backlog()
        snap2 = await dispatcher.sample_backlog()

        assert snap1 is not None
        assert snap2 is not None
        assert snap1.pending == 1
        assert snap2.pending == 2
        assert len(calls) == 2

    @pytest.mark.asyncio
    async def test_maybe_sample_respects_throttle(self, monkeypatch) -> None:
        """Back-to-back ``_maybe_sample_backlog`` calls sample at most once."""
        from platform_events import outbox as outbox_mod
        from platform_events.outbox import OutboxBacklogStatus

        calls: list[int] = []

        async def _fake(model: Any, *, age_threshold_s: float = 60.0) -> OutboxBacklogStatus:
            calls.append(1)
            return OutboxBacklogStatus(
                pending=0,
                aged_pending=0,
                poison=0,
                oldest_pending_age_s=0.0,
                age_threshold_s=age_threshold_s,
            )

        monkeypatch.setattr(outbox_mod, "backlog_status", _fake)
        monkeypatch.setattr(outbox_mod, "_update_backlog_metrics", lambda _n, _s: None)

        dispatcher = self._build(sample_interval_s=3600.0)

        # First call passes the throttle (no prior sample).
        await dispatcher._maybe_sample_backlog()
        # Second and third calls are inside the 3600s window —
        # throttle should skip them.
        await dispatcher._maybe_sample_backlog()
        await dispatcher._maybe_sample_backlog()

        assert len(calls) == 1

    @pytest.mark.asyncio
    async def test_sample_exception_is_swallowed_and_logged(self, monkeypatch) -> None:
        """A failed sample returns None and does not raise.

        The dispatcher loop calls ``_maybe_sample_backlog`` after every
        drain — a raise would kill the poll loop and hide the real
        trading work behind an observability glitch.
        """
        from platform_events import outbox as outbox_mod

        async def _boom(model: Any, *, age_threshold_s: float = 60.0) -> Any:
            raise RuntimeError("db down")

        monkeypatch.setattr(outbox_mod, "backlog_status", _boom)

        dispatcher = self._build()

        result = await dispatcher.sample_backlog()

        assert result is None
        # Snapshot state is untouched.
        assert dispatcher.last_backlog is None
        assert dispatcher.last_sample_at is None
