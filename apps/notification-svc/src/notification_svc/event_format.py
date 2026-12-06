"""Turn platform event envelopes into one-line operator notifications.

Pure functions only: no I/O, no clock. The consumer decides where the
notification goes (journal, Slack); this module decides what it says.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

_UNKNOWN = "?"


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass(frozen=True, slots=True)
class Notification:
    severity: Severity
    text: str

    @property
    def slack_text(self) -> str:
        return f"[{self.severity.value.upper()}] {self.text}"


def _payload(envelope: dict[str, Any]) -> dict[str, Any]:
    payload = envelope.get("payload")
    return payload if isinstance(payload, dict) else {}


def _environment(envelope: dict[str, Any]) -> str:
    return str(_payload(envelope).get("environment") or envelope.get("environment") or _UNKNOWN)


def _kill_switch_engaged(envelope: dict[str, Any]) -> Notification:
    p = _payload(envelope)
    text = (
        f"Kill switch ENGAGED ({_environment(envelope)}) by {p.get('actor', _UNKNOWN)}: "
        f"{p.get('reason', 'no reason given')}"
    )
    return Notification(Severity.CRITICAL, text)


def _kill_switch_released(envelope: dict[str, Any]) -> Notification:
    p = _payload(envelope)
    text = (
        f"Kill switch released ({_environment(envelope)}) by {p.get('actor', _UNKNOWN)}: "
        f"{p.get('reason', 'no reason given')}"
    )
    return Notification(Severity.WARNING, text)


def _strategy_promoted(envelope: dict[str, Any]) -> Notification:
    p = _payload(envelope)
    text = (
        f"Strategy {p.get('strategy_id', _UNKNOWN)} v{p.get('strategy_version', _UNKNOWN)} promoted "
        f"{p.get('from_stage', _UNKNOWN)} → {p.get('to_stage', _UNKNOWN)} by {p.get('promoted_by', _UNKNOWN)}"
    )
    return Notification(Severity.INFO, text)


def _admin_action(envelope: dict[str, Any]) -> Notification:
    metadata = envelope.get("metadata")
    meta = metadata if isinstance(metadata, dict) else {}
    action = str(envelope.get("event_type", "")).removeprefix("audit.admin.") or _UNKNOWN
    target = meta.get("target") or "-"
    text = f"Admin action {action} by {meta.get('actor', _UNKNOWN)} on {target}"
    return Notification(Severity.INFO, text)


_EXACT: dict[str, Callable[[dict[str, Any]], Notification]] = {
    "gov.kill_switch.engaged": _kill_switch_engaged,
    "gov.kill_switch.released": _kill_switch_released,
    "governance.strategy.promoted": _strategy_promoted,
}

_PREFIX: tuple[tuple[str, Callable[[dict[str, Any]], Notification]], ...] = (("audit.admin.", _admin_action),)


def format_event(envelope: dict[str, Any]) -> Notification:
    """Return the notification for ``envelope``; unknown types get a generic line."""
    event_type = str(envelope.get("event_type", "unknown"))
    formatter = _EXACT.get(event_type)
    if formatter is None:
        formatter = next((f for prefix, f in _PREFIX if event_type.startswith(prefix)), None)
    if formatter is not None:
        return formatter(envelope)
    source = envelope.get("source", _UNKNOWN)
    return Notification(Severity.INFO, f"Event {event_type} from {source} ({_environment(envelope)})")
