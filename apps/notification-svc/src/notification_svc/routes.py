"""Alertmanager webhook receiver.

Why this exists: an alert rule is only useful if it reaches someone, and
Prometheus alone has no delivery path.

This endpoint is the terminal hop of the chain:

    Prometheus -> Alertmanager (docker-compose) -> POST /api/v1/alerts/webhook

Behaviour, in order:
1. Structured log line per alert (always).
2. Append to a local JSONL journal (always; survives restarts, greppable).
3. Post to Slack IF ``NOTIFICATION_SLACK_WEBHOOK_URL`` is configured
   (best-effort; a Slack failure never fails the request — Alertmanager
   would retry and duplicate the journal entries).

The endpoint always returns 200 once the journal write succeeds, so
Alertmanager does not re-deliver.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from notification_svc.delivery import append_journal, post_slack
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/alerts", tags=["alerts"])


def _format_slack_text(payload: dict[str, Any]) -> str:
    lines: list[str] = []
    status = payload.get("status", "unknown")
    for alert in payload.get("alerts", []):
        labels = alert.get("labels", {})
        annotations = alert.get("annotations", {})
        name = labels.get("alertname", "unknown")
        severity = labels.get("severity", "none")
        summary = annotations.get("summary", "")
        lines.append(f"[{status.upper()}] {name} (severity={severity}) — {summary}")
    return "\n".join(lines) or f"[{status.upper()}] (no alerts in payload)"


@router.post("/webhook")
async def alertmanager_webhook(request: Request) -> dict[str, Any]:
    """Receive an Alertmanager webhook payload (v4 format)."""
    settings = request.app.state.settings
    payload: dict[str, Any] = await request.json()

    now = get_clock().now()
    alerts = payload.get("alerts", [])
    for alert in alerts:
        labels = alert.get("labels", {})
        logger.warning(
            "alert_received",
            alertname=labels.get("alertname", "unknown"),
            severity=labels.get("severity", "none"),
            status=alert.get("status", payload.get("status", "unknown")),
            summary=alert.get("annotations", {}).get("summary", ""),
        )

    append_journal(settings.alerts_journal_path, {"received_at": now.isoformat(), "payload": payload})

    slack_delivered = False
    if settings.slack_webhook_url:
        slack_delivered = await post_slack(settings.slack_webhook_url, _format_slack_text(payload))

    return {
        "status": "ok",
        "alerts_received": len(alerts),
        "journaled": True,
        "slack_delivered": slack_delivered,
    }
