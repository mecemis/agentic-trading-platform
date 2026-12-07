"""The operator notification feed: both journals, newest first.

The events journal holds one formatted notification per record; the alerts
journal holds one Alertmanager delivery per record, which may carry several
alerts. The feed flattens both into one shape so the dashboard need not know
either journal format.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from notification_svc.feed import alert_items, event_item, notification_feed

pytestmark = pytest.mark.unit


def _write(path: Path, records: list[object]) -> None:
    path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in records))


EVENT_RECORD = {
    "received_at": "2026-12-07T10:00:00+00:00",
    "severity": "critical",
    "text": "Kill switch ENGAGED (paper) by operator-1: drill",
    "event": {"event_id": "ev-1", "event_type": "risk.kill_switch.engaged", "environment": "paper"},
}

ALERT_RECORD = {
    "received_at": "2026-12-07T11:00:00+00:00",
    "payload": {
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "labels": {"alertname": "EventDlqRateHigh", "severity": "page", "service": "feature-engine-svc"},
                "annotations": {"summary": "DLQ rate high"},
            },
            {
                "status": "resolved",
                "labels": {"alertname": "DiskAlmostFull", "severity": "warning"},
                "annotations": {},
            },
        ],
    },
}


def test_an_event_record_becomes_one_item() -> None:
    assert event_item(EVENT_RECORD) == {
        "id": "ev-1",
        "received_at": "2026-12-07T10:00:00+00:00",
        "source": "event",
        "severity": "critical",
        "title": "risk.kill_switch.engaged",
        "text": "Kill switch ENGAGED (paper) by operator-1: drill",
        "status": None,
    }


def test_each_alert_in_a_delivery_becomes_an_item_with_mapped_severity() -> None:
    items = alert_items(ALERT_RECORD)
    assert [(i["title"], i["severity"], i["status"]) for i in items] == [
        ("EventDlqRateHigh", "critical", "firing"),
        ("DiskAlmostFull", "warning", "resolved"),
    ]
    assert items[0]["source"] == "alertmanager"
    assert items[0]["text"] == "DLQ rate high (feature-engine-svc)"
    assert items[1]["text"] == "DiskAlmostFull"
    assert items[0]["id"] != items[1]["id"]


def test_an_unknown_alert_severity_is_info() -> None:
    record = {"received_at": "t", "payload": {"alerts": [{"labels": {"alertname": "X", "severity": "ticket?"}}]}}
    assert alert_items(record)[0]["severity"] == "info"


def test_the_feed_merges_both_journals_newest_first_and_limits(tmp_path: Path) -> None:
    events, alerts = tmp_path / "events.jsonl", tmp_path / "alerts.jsonl"
    older = {**EVENT_RECORD, "received_at": "2026-12-07T09:00:00+00:00", "event": {"event_id": "ev-0"}}
    _write(events, [older, EVENT_RECORD])
    _write(alerts, [ALERT_RECORD])

    feed = notification_feed(alerts_path=str(alerts), events_path=str(events), limit=3)

    assert [i["received_at"][11:16] for i in feed] == ["11:00", "11:00", "10:00"]


def test_missing_journals_are_an_empty_feed(tmp_path: Path) -> None:
    assert notification_feed(alerts_path=str(tmp_path / "a"), events_path=str(tmp_path / "e"), limit=10) == []


def test_a_malformed_line_is_skipped_not_fatal(tmp_path: Path) -> None:
    events = tmp_path / "events.jsonl"
    _write(events, ["{not json", EVENT_RECORD, '"a string"'])

    feed = notification_feed(alerts_path=str(tmp_path / "a"), events_path=str(events), limit=10)

    assert [i["id"] for i in feed] == ["ev-1"]
