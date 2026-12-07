"""The operator notification feed: both journals, one shape, newest first.

The events journal holds one formatted notification per record (severity
already decided by :mod:`notification_svc.event_format`); the alerts journal
holds one Alertmanager delivery per record, which may carry several alerts.
The feed flattens both so a reader never needs either journal format.

Reading keeps only the last ``limit`` records of each journal in memory; the
file is still streamed once, which is fine at journal sizes an operator box
produces.
"""

from __future__ import annotations

import json
from collections import deque
from pathlib import Path
from typing import Any

from platform_observability import get_logger

logger = get_logger(__name__)

# Alertmanager severity labels -> the feed's three levels (event_format.Severity).
_ALERT_SEVERITY = {"page": "critical", "critical": "critical", "warning": "warning"}
_DEFAULT_SEVERITY = "info"


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def event_item(record: dict[str, Any]) -> dict[str, Any]:
    """One events-journal record as a feed item."""
    event = _mapping(record.get("event"))
    received_at = str(record.get("received_at", ""))
    return {
        "id": str(event.get("event_id") or f"ev:{received_at}"),
        "received_at": received_at,
        "source": "event",
        "severity": str(record.get("severity", _DEFAULT_SEVERITY)),
        "title": str(event.get("event_type", "")),
        "text": str(record.get("text", "")),
        "status": None,
    }


def _alert_text(alertname: str, labels: dict[str, Any], annotations: dict[str, Any]) -> str:
    summary = str(annotations.get("summary") or alertname)
    service = labels.get("service")
    return f"{summary} ({service})" if service else summary


def alert_items(record: dict[str, Any]) -> list[dict[str, Any]]:
    """One Alertmanager delivery as one feed item per alert it carried."""
    payload = _mapping(record.get("payload"))
    received_at = str(record.get("received_at", ""))
    items: list[dict[str, Any]] = []
    for index, alert in enumerate(payload.get("alerts") or []):
        labels = _mapping(alert.get("labels"))
        annotations = _mapping(alert.get("annotations"))
        alertname = str(labels.get("alertname", "unknown"))
        items.append(
            {
                "id": f"am:{received_at}:{index}",
                "received_at": received_at,
                "source": "alertmanager",
                "severity": _ALERT_SEVERITY.get(str(labels.get("severity", "")), _DEFAULT_SEVERITY),
                "title": alertname,
                "text": _alert_text(alertname, labels, annotations),
                "status": alert.get("status", payload.get("status")),
            }
        )
    return items


def _tail_records(path: str, limit: int) -> list[dict[str, Any]]:
    """The last ``limit`` well-formed records of a JSONL journal ([] if absent)."""
    journal = Path(path)
    if not journal.exists():
        return []
    with journal.open() as f:
        lines = deque(f, maxlen=limit)
    records: list[dict[str, Any]] = []
    skipped = 0
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            skipped += 1
            continue
        if isinstance(record, dict):
            records.append(record)
        else:
            skipped += 1
    if skipped:
        logger.warning("journal_lines_skipped", path=path, skipped=skipped)
    return records


def notification_feed(*, alerts_path: str, events_path: str, limit: int) -> list[dict[str, Any]]:
    """Both journals as feed items, newest first, at most ``limit``."""
    items = [event_item(r) for r in _tail_records(events_path, limit)]
    for record in _tail_records(alerts_path, limit):
        items.extend(alert_items(record))
    return sorted(items, key=lambda i: i["received_at"], reverse=True)[:limit]
