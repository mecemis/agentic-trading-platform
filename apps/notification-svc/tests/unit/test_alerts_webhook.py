"""Alertmanager webhook receiver behaviour.

The journal write is the guaranteed tier (works with zero secrets); Slack is
best-effort on top and must never fail the request (Alertmanager would retry
and duplicate journal entries).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from notification_svc.config import NotificationSettings
from notification_svc.main import create_app

AM_PAYLOAD = {
    "version": "4",
    "status": "firing",
    "alerts": [
        {
            "status": "firing",
            "labels": {"alertname": "RegimeAgentSilent", "severity": "page"},
            "annotations": {"summary": "Regime-agent emitted zero events in last 5 min"},
        },
        {
            "status": "firing",
            "labels": {"alertname": "EventDlqRateHigh", "severity": "page", "service": "feature-engine-svc"},
            "annotations": {"summary": "DLQ rate high"},
        },
    ],
}


@pytest.fixture()
def client(tmp_path):
    settings = NotificationSettings(
        auth_required=False,
        alerts_journal_path=str(tmp_path / "journal.jsonl"),
        slack_webhook_url="",
    )
    app = create_app(settings)
    return TestClient(app), settings


@pytest.mark.unit
class TestAlertmanagerWebhook:
    def test_journals_every_delivery(self, client) -> None:
        c, settings = client
        resp = c.post("/api/v1/alerts/webhook", json=AM_PAYLOAD)
        assert resp.status_code == 200
        body = resp.json()
        assert body["alerts_received"] == 2
        assert body["journaled"] is True
        assert body["slack_delivered"] is False  # no webhook configured

        lines = Path(settings.alerts_journal_path).read_text().strip().split("\n")
        assert len(lines) == 1
        entry = json.loads(lines[0])
        assert entry["payload"]["alerts"][0]["labels"]["alertname"] == "RegimeAgentSilent"
        assert "received_at" in entry

    def test_appends_across_deliveries(self, client) -> None:
        c, settings = client
        c.post("/api/v1/alerts/webhook", json=AM_PAYLOAD)
        c.post("/api/v1/alerts/webhook", json={"status": "resolved", "alerts": []})
        lines = Path(settings.alerts_journal_path).read_text().strip().split("\n")
        assert len(lines) == 2

    def test_slack_failure_never_fails_request(self, tmp_path) -> None:
        # Unroutable Slack webhook: request must still 200 and journal.
        settings = NotificationSettings(
            auth_required=False,
            alerts_journal_path=str(tmp_path / "journal.jsonl"),
            slack_webhook_url="http://127.0.0.1:1/nope",
        )
        c = TestClient(create_app(settings))
        resp = c.post("/api/v1/alerts/webhook", json=AM_PAYLOAD)
        assert resp.status_code == 200
        assert resp.json()["slack_delivered"] is False
        assert len(Path(settings.alerts_journal_path).read_text().strip().split("\n")) == 1

    def test_empty_alert_list_is_fine(self, client) -> None:
        c, _ = client
        resp = c.post("/api/v1/alerts/webhook", json={"status": "firing", "alerts": []})
        assert resp.status_code == 200
        assert resp.json()["alerts_received"] == 0
