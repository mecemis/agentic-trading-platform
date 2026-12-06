"""NATS consumer that turns operator-relevant platform events into notifications.

Why it runs in the background: notification-svc is also the Alertmanager
receiver, and that path must keep working while NATS is down. ``start``
returns immediately; a task connects with exponential backoff and subscribes
once the broker answers.

Per event: format it, log it, append it to the events journal (guaranteed;
a failure raises so the bus naks and redelivers), then post to Slack
(best-effort). Event ids already journaled are remembered in a bounded
window so a redelivery is not notified twice.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from notification_svc.config import NotificationSettings
from notification_svc.delivery import append_journal, post_slack
from notification_svc.event_format import Severity, format_event
from platform_config import get_clock, get_nats
from platform_events.streams import Streams
from platform_events.subjects import Subjects
from platform_observability import get_logger

logger = get_logger(__name__)

SERVICE_NAME = "notification-svc"

NOTIFY_SUBJECTS: tuple[str, ...] = (
    Subjects.KILL_SWITCH_ENGAGED.format(),
    Subjects.KILL_SWITCH_RELEASED.format(),
    Subjects.STRATEGY_PROMOTED.pattern.replace("{strategy_id}", "*"),
    "audit.admin.>",
)

Handler = Callable[[dict[str, Any]], Awaitable[None]]
Sleep = Callable[[float], Awaitable[None]]


class EventBus(Protocol):
    async def connect(self, url: str) -> None: ...

    async def subscribe(
        self,
        subject: str,
        durable: str,
        handler: Handler,
        *,
        stream: str | None = None,
        deliver_policy: str = "new",
    ) -> None: ...

    async def close(self) -> None: ...


def _durable_name(subject: str) -> str:
    token = subject.replace(".", "-").replace("*", "all").replace(">", "wildcard")
    return f"{SERVICE_NAME}-{token}"


class EventConsumer:
    def __init__(
        self,
        settings: NotificationSettings,
        *,
        bus: EventBus | None = None,
        sleep: Sleep | None = None,
    ) -> None:
        self._settings = settings
        self._bus: EventBus = bus if bus is not None else get_nats()
        self._sleep: Sleep = sleep if sleep is not None else get_clock().sleep
        self._task: asyncio.Task[None] | None = None
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._connected = False
        self._subscribed = False
        self._counters = {
            "connect_failures": 0,
            "events_notified": 0,
            "duplicates_skipped": 0,
            "malformed_dropped": 0,
            "slack_failures": 0,
        }

    @property
    def status(self) -> dict[str, Any]:
        return {"connected": self._connected, "subscribed": self._subscribed, **self._counters}

    def start(self) -> None:
        """Begin connecting and subscribing in the background."""
        if self._task is None:
            self._task = asyncio.create_task(self._connect_and_subscribe())

    async def stop(self) -> None:
        """Cancel a pending connect and drain the connection if one was made."""
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._connected:
            await self._bus.close()
            self._connected = False
        self._subscribed = False
        logger.info("event_consumer_stopped", **self._counters)

    async def _connect_and_subscribe(self) -> None:
        delay = self._settings.nats_retry_initial_s
        while True:
            try:
                await self._bus.connect(self._settings.nats_url)
                break
            except Exception as exc:  # noqa: BLE001 - any connect error means "retry later"
                self._counters["connect_failures"] += 1
                logger.warning("event_consumer_connect_failed", error=str(exc), retry_in_s=delay)
                await self._sleep(delay)
                delay = min(delay * 2, self._settings.nats_retry_max_s)
        self._connected = True
        for subject in NOTIFY_SUBJECTS:
            await self._bus.subscribe(
                subject=subject,
                durable=_durable_name(subject),
                handler=self.handle,
                stream=Streams.for_subject(subject),
                deliver_policy="new",
            )
        self._subscribed = True
        logger.info("event_consumer_subscribed", subjects=list(NOTIFY_SUBJECTS))

    async def handle(self, envelope: dict[str, Any]) -> None:
        """Notify one event. Raises only when the journal write fails."""
        if not isinstance(envelope, dict):
            self._counters["malformed_dropped"] += 1
            logger.warning("event_consumer_malformed", payload_type=type(envelope).__name__)
            return

        event_id = envelope.get("event_id")
        if event_id and event_id in self._seen:
            self._counters["duplicates_skipped"] += 1
            return

        note = format_event(envelope)
        log = logger.warning if note.severity is not Severity.INFO else logger.info
        log("event_notification", event_type=envelope.get("event_type"), severity=note.severity.value, text=note.text)

        append_journal(
            self._settings.events_journal_path,
            {
                "received_at": get_clock().now().isoformat(),
                "severity": note.severity.value,
                "text": note.text,
                "event": envelope,
            },
        )
        if event_id:
            self._remember(str(event_id))
        self._counters["events_notified"] += 1

        if self._settings.slack_webhook_url:
            delivered = await post_slack(self._settings.slack_webhook_url, note.slack_text)
            if not delivered:
                self._counters["slack_failures"] += 1

    def _remember(self, event_id: str) -> None:
        self._seen[event_id] = None
        while len(self._seen) > self._settings.dedup_window_size:
            self._seen.popitem(last=False)
