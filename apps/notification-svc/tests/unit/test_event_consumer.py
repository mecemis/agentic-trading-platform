"""NATS event consumer behaviour.

The consumer must never take the Alertmanager webhook down with it: NATS is
connected in the background and retried until it answers. Once subscribed,
every event is journaled (the guaranteed tier) and posted to Slack on a
best-effort basis. A journal failure raises so the bus naks and redelivers;
a redelivered event that was already journaled is not written twice.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from notification_svc.config import NotificationSettings
from notification_svc.event_consumer import NOTIFY_SUBJECTS, EventConsumer

KILL_SWITCH = {
    "event_id": "evt-kill-1",
    "event_type": "gov.kill_switch.engaged",
    "source": "risk-engine-svc",
    "environment": "paper",
    "payload": {"engaged": True, "environment": "paper", "reason": "drawdown", "actor": "ops"},
}


class _FakeBus:
    """Records subscriptions; fails ``connect`` a set number of times."""

    def __init__(self, connect_failures: int = 0) -> None:
        self.connect_failures = connect_failures
        self.connect_calls = 0
        self.subscriptions: list[dict[str, Any]] = []
        self.closed = False

    async def connect(self, url: str) -> None:
        self.connect_calls += 1
        if self.connect_calls <= self.connect_failures:
            raise OSError("nats unreachable")

    async def subscribe(
        self, subject: str, durable: str, handler: Any, *, stream: str | None = None, deliver_policy: str = "new"
    ) -> None:
        self.subscriptions.append(
            {
                "subject": subject,
                "durable": durable,
                "handler": handler,
                "stream": stream,
                "deliver_policy": deliver_policy,
            }
        )

    async def close(self) -> None:
        self.closed = True


async def _no_sleep(_seconds: float) -> None:
    await asyncio.sleep(0)


def _settings(tmp_path: Path, **overrides: Any) -> NotificationSettings:
    return NotificationSettings(
        auth_required=False,
        events_journal_path=str(tmp_path / "events.jsonl"),
        slack_webhook_url="",
        **overrides,
    )


async def _started(consumer: EventConsumer) -> None:
    consumer.start()
    for _ in range(100):
        if consumer.status["subscribed"]:
            return
        await asyncio.sleep(0)
    raise AssertionError("consumer never subscribed")


def _journal_lines(settings: NotificationSettings) -> list[dict[str, Any]]:
    path = Path(settings.events_journal_path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


@pytest.mark.unit
@pytest.mark.asyncio
class TestSubscription:
    async def test_subscribes_to_every_notify_subject_with_explicit_stream(self, tmp_path) -> None:
        bus = _FakeBus()
        consumer = EventConsumer(_settings(tmp_path), bus=bus, sleep=_no_sleep)
        await _started(consumer)

        assert [s["subject"] for s in bus.subscriptions] == list(NOTIFY_SUBJECTS)
        assert all(s["stream"] for s in bus.subscriptions)
        assert all(s["deliver_policy"] == "new" for s in bus.subscriptions)
        durables = [s["durable"] for s in bus.subscriptions]
        assert len(set(durables)) == len(durables)
        assert all(d.startswith("notification-svc-") for d in durables)
        await consumer.stop()

    async def test_notify_subjects_cover_kill_switch_promotions_and_admin(self) -> None:
        assert "gov.kill_switch.engaged" in NOTIFY_SUBJECTS
        assert "gov.kill_switch.released" in NOTIFY_SUBJECTS
        assert "gov.strategy.promoted.*" in NOTIFY_SUBJECTS
        assert "audit.admin.>" in NOTIFY_SUBJECTS

    async def test_retries_connect_until_nats_answers(self, tmp_path) -> None:
        bus = _FakeBus(connect_failures=3)
        consumer = EventConsumer(_settings(tmp_path), bus=bus, sleep=_no_sleep)
        await _started(consumer)

        assert bus.connect_calls == 4
        assert consumer.status["connect_failures"] == 3
        await consumer.stop()

    async def test_backoff_doubles_and_is_capped(self, tmp_path) -> None:
        delays: list[float] = []

        async def _record(seconds: float) -> None:
            delays.append(seconds)

        bus = _FakeBus(connect_failures=6)
        settings = _settings(tmp_path, nats_retry_initial_s=1.0, nats_retry_max_s=8.0)
        consumer = EventConsumer(settings, bus=bus, sleep=_record)
        await _started(consumer)

        assert delays == [1.0, 2.0, 4.0, 8.0, 8.0, 8.0]
        await consumer.stop()

    async def test_stop_before_nats_answers_cancels_the_retry_loop(self, tmp_path) -> None:
        bus = _FakeBus(connect_failures=10**6)
        consumer = EventConsumer(_settings(tmp_path), bus=bus, sleep=_no_sleep)
        consumer.start()
        await asyncio.sleep(0)
        await consumer.stop()

        assert consumer.status["subscribed"] is False
        assert bus.closed is False  # never connected, nothing to drain

    async def test_stop_closes_the_connection_once_subscribed(self, tmp_path) -> None:
        bus = _FakeBus()
        consumer = EventConsumer(_settings(tmp_path), bus=bus, sleep=_no_sleep)
        await _started(consumer)
        await consumer.stop()

        assert bus.closed is True


@pytest.mark.unit
@pytest.mark.asyncio
class TestHandling:
    async def test_journals_the_event_with_its_notification(self, tmp_path) -> None:
        settings = _settings(tmp_path)
        consumer = EventConsumer(settings, bus=_FakeBus(), sleep=_no_sleep)

        await consumer.handle(KILL_SWITCH)

        lines = _journal_lines(settings)
        assert len(lines) == 1
        assert lines[0]["event"]["event_id"] == "evt-kill-1"
        assert lines[0]["severity"] == "critical"
        assert "Kill switch ENGAGED" in lines[0]["text"]
        assert "received_at" in lines[0]
        assert consumer.status["events_notified"] == 1

    async def test_redelivered_event_is_journaled_once(self, tmp_path) -> None:
        settings = _settings(tmp_path)
        consumer = EventConsumer(settings, bus=_FakeBus(), sleep=_no_sleep)

        await consumer.handle(KILL_SWITCH)
        await consumer.handle(KILL_SWITCH)

        assert len(_journal_lines(settings)) == 1
        assert consumer.status["duplicates_skipped"] == 1

    async def test_events_without_id_are_never_deduplicated(self, tmp_path) -> None:
        settings = _settings(tmp_path)
        consumer = EventConsumer(settings, bus=_FakeBus(), sleep=_no_sleep)
        event = {k: v for k, v in KILL_SWITCH.items() if k != "event_id"}

        await consumer.handle(event)
        await consumer.handle(event)

        assert len(_journal_lines(settings)) == 2

    async def test_dedup_memory_is_bounded(self, tmp_path) -> None:
        settings = _settings(tmp_path, dedup_window_size=2)
        consumer = EventConsumer(settings, bus=_FakeBus(), sleep=_no_sleep)

        for event_id in ("a", "b", "c", "a"):
            await consumer.handle({**KILL_SWITCH, "event_id": event_id})

        # "a" fell out of the window when "c" arrived, so it is journaled again.
        assert [line["event"]["event_id"] for line in _journal_lines(settings)] == ["a", "b", "c", "a"]

    async def test_journal_failure_raises_and_allows_redelivery(self, tmp_path) -> None:
        blocker = tmp_path / "not-a-dir"
        blocker.write_text("")
        settings = _settings(tmp_path)
        settings = settings.model_copy(update={"events_journal_path": str(blocker / "events.jsonl")})
        consumer = EventConsumer(settings, bus=_FakeBus(), sleep=_no_sleep)

        with pytest.raises(OSError):
            await consumer.handle(KILL_SWITCH)

        fixed = settings.model_copy(update={"events_journal_path": str(tmp_path / "events.jsonl")})
        consumer._settings = fixed  # the disk comes back
        await consumer.handle(KILL_SWITCH)
        assert len(_journal_lines(fixed)) == 1

    async def test_slack_failure_never_raises(self, tmp_path) -> None:
        settings = _settings(tmp_path).model_copy(update={"slack_webhook_url": "http://127.0.0.1:1/nope"})
        consumer = EventConsumer(settings, bus=_FakeBus(), sleep=_no_sleep)

        await consumer.handle(KILL_SWITCH)

        assert len(_journal_lines(settings)) == 1
        assert consumer.status["slack_failures"] == 1

    async def test_non_dict_payload_is_dropped_without_raising(self, tmp_path) -> None:
        settings = _settings(tmp_path)
        consumer = EventConsumer(settings, bus=_FakeBus(), sleep=_no_sleep)

        await consumer.handle(["not", "an", "envelope"])  # type: ignore[arg-type]

        assert _journal_lines(settings) == []
        assert consumer.status["malformed_dropped"] == 1
