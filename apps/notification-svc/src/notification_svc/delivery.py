"""Delivery tiers shared by the Alertmanager webhook and the NATS consumer.

The JSONL journal is the guaranteed tier: it needs no secrets, survives
restarts and is greppable. A journal write failure raises so the caller can
refuse the delivery and let the sender retry. Slack is best-effort on top and
never raises.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from platform_observability import get_logger

logger = get_logger(__name__)

SLACK_TIMEOUT_S = 5.0


def append_journal(path: str, record: dict[str, Any]) -> None:
    """Append ``record`` as one JSON line to the journal at ``path``."""
    journal = Path(path)
    journal.parent.mkdir(parents=True, exist_ok=True)
    with journal.open("a") as f:
        f.write(json.dumps(record, default=str) + "\n")


async def post_slack(webhook_url: str, text: str) -> bool:
    """Post ``text`` to a Slack incoming webhook; return whether it was accepted."""
    try:
        async with httpx.AsyncClient(timeout=SLACK_TIMEOUT_S) as client:
            resp = await client.post(webhook_url, json={"text": text})
            resp.raise_for_status()
        return True
    except Exception as exc:  # noqa: BLE001 - delivery is best-effort by design
        logger.warning("slack_post_failed", error=str(exc))
        return False
