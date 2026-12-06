"""Turning platform events into operator notifications.

Each notified event type gets a severity and a one-line text an operator can
act on without opening the dashboard. Unknown event types still produce a
line, so a new subject added to the subscription list is never silent.
"""

from __future__ import annotations

from typing import Any

import pytest
from notification_svc.event_format import Severity, format_event


def _envelope(event_type: str, payload: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "event_id": "evt-1",
        "event_type": event_type,
        "source": "test",
        "environment": "paper",
        "timestamp": "2026-12-06T12:00:00+00:00",
        "payload": payload,
        **extra,
    }


@pytest.mark.unit
class TestFormatEvent:
    def test_kill_switch_engaged_is_critical(self) -> None:
        note = format_event(
            _envelope(
                "gov.kill_switch.engaged",
                {"engaged": True, "environment": "paper", "reason": "drawdown limit", "actor": "ops@desk"},
            )
        )
        assert note.severity is Severity.CRITICAL
        assert "Kill switch ENGAGED" in note.text
        assert "paper" in note.text
        assert "drawdown limit" in note.text
        assert "ops@desk" in note.text

    def test_kill_switch_released_is_warning(self) -> None:
        note = format_event(
            _envelope(
                "gov.kill_switch.released",
                {"engaged": False, "environment": "paper", "reason": "reviewed", "actor": "ops@desk"},
            )
        )
        assert note.severity is Severity.WARNING
        assert "Kill switch released" in note.text
        assert "reviewed" in note.text

    def test_strategy_promotion_names_the_stages(self) -> None:
        note = format_event(
            _envelope(
                "governance.strategy.promoted",
                {
                    "strategy_id": "sma-cross",
                    "strategy_version": "1.2.0",
                    "from_stage": "backtest",
                    "to_stage": "paper",
                    "promoted_by": "promotion-svc",
                },
            )
        )
        assert note.severity is Severity.INFO
        assert "sma-cross" in note.text
        assert "1.2.0" in note.text
        assert "backtest → paper" in note.text
        assert "promotion-svc" in note.text

    def test_admin_action_names_actor_and_target(self) -> None:
        note = format_event(
            _envelope(
                "audit.admin.strategy_disabled",
                {},
                metadata={"actor": "alice", "target": "sma-cross"},
            )
        )
        assert note.severity is Severity.INFO
        assert "strategy_disabled" in note.text
        assert "alice" in note.text
        assert "sma-cross" in note.text

    def test_unknown_event_type_still_produces_a_line(self) -> None:
        note = format_event(_envelope("gov.something.new", {"x": 1}))
        assert note.severity is Severity.INFO
        assert "gov.something.new" in note.text

    def test_missing_fields_do_not_raise(self) -> None:
        note = format_event({"event_type": "gov.kill_switch.engaged"})
        assert note.severity is Severity.CRITICAL
        assert "Kill switch ENGAGED" in note.text

    def test_slack_text_carries_the_severity(self) -> None:
        note = format_event(_envelope("gov.kill_switch.engaged", {"reason": "x"}))
        assert note.slack_text.startswith("[CRITICAL]")
