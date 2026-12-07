"""GET /api/v1/notifications: the feed over HTTP, behind READ_DASHBOARD."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from notification_svc.config import NotificationSettings
from notification_svc.main import create_app
from platform_security import Role
from service_hardening_utils import bearer, get_test_jwt_settings

pytestmark = pytest.mark.unit

JWT = get_test_jwt_settings()


def _app(tmp_path: Path, *, auth_required: bool) -> TestClient:
    events = tmp_path / "events.jsonl"
    events.write_text(
        json.dumps(
            {
                "received_at": "2026-12-07T10:00:00+00:00",
                "severity": "warning",
                "text": "Strategy sma promoted",
                "event": {"event_id": "ev-1", "event_type": "strategy.promoted"},
            }
        )
        + "\n"
    )
    settings = NotificationSettings(
        auth_required=auth_required,
        events_enabled=False,
        alerts_journal_path=str(tmp_path / "alerts.jsonl"),
        events_journal_path=str(events),
    )
    return TestClient(create_app(settings, jwt_settings=JWT))


def test_the_feed_needs_a_token(tmp_path: Path) -> None:
    assert _app(tmp_path, auth_required=True).get("/api/v1/notifications").status_code == 401


def test_a_gateway_token_reads_the_feed(tmp_path: Path) -> None:
    resp = _app(tmp_path, auth_required=True).get(
        "/api/v1/notifications", params={"limit": 5}, headers=bearer(subject="api-gateway", roles=[Role.GATEWAY])
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["limit"] == 5
    assert [i["id"] for i in body["items"]] == ["ev-1"]


def test_the_limit_is_bounded(tmp_path: Path) -> None:
    assert _app(tmp_path, auth_required=False).get("/api/v1/notifications", params={"limit": 0}).status_code == 422
