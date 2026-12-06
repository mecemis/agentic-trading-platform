"""App lifespan wiring of the NATS event consumer.

The consumer starts with the app and stops with it; with events disabled the
service never touches NATS. ``/status`` reports which of the two it is.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from notification_svc.config import NotificationSettings
from notification_svc.main import create_app


class _Bus:
    def __init__(self) -> None:
        self.subjects: list[str] = []
        self.closed = False

    async def connect(self, url: str) -> None:
        return None

    async def subscribe(self, subject: str, durable: str, handler: Any, **_: Any) -> None:
        self.subjects.append(subject)

    async def close(self) -> None:
        self.closed = True


def _settings(tmp_path, **overrides: Any) -> NotificationSettings:
    return NotificationSettings(
        auth_required=False,
        alerts_journal_path=str(tmp_path / "alerts.jsonl"),
        events_journal_path=str(tmp_path / "events.jsonl"),
        **overrides,
    )


@pytest.mark.unit
def test_consumer_runs_for_the_life_of_the_app(tmp_path, monkeypatch) -> None:
    bus = _Bus()
    monkeypatch.setattr("notification_svc.event_consumer.get_nats", lambda: bus)

    with TestClient(create_app(_settings(tmp_path))) as client:
        # Subscription happens in a background task; give it a few turns.
        for _ in range(50):
            body = client.get("/status").json()
            if body["events"].get("subscribed"):
                break
        assert body["events"]["enabled"] is True
        assert body["events"]["subscribed"] is True
        assert "gov.kill_switch.engaged" in bus.subjects

    assert bus.closed is True


@pytest.mark.unit
def test_events_disabled_never_touches_nats(tmp_path, monkeypatch) -> None:
    def _fail() -> None:
        raise AssertionError("NATS must not be used when events are disabled")

    monkeypatch.setattr("notification_svc.event_consumer.get_nats", _fail)

    with TestClient(create_app(_settings(tmp_path, events_enabled=False))) as client:
        body = client.get("/status").json()
        assert body["events"] == {"enabled": False}
        assert client.post("/api/v1/alerts/webhook", json={"status": "firing", "alerts": []}).status_code == 200
