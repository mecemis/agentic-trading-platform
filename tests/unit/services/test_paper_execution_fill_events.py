"""An approved intent, driven through paper-execution to an open position.

This exercises the fill path itself rather than the builders under it, because
that is where it was broken: `_build_fill_events` takes `venue` positionally,
and the intent handler passed it BOTH positionally and by keyword. Every paper
fill therefore raised

    TypeError: got multiple values for argument 'venue'

inside the `build_events` callback that `apply_fill_to_order` runs in the fill
transaction. The transaction rolled back, so a manual paper order was approved
by the risk engine, published, consumed — and then quietly never opened a
position. The builders were fine in isolation; only the call site was wrong,
and nothing drove the call site.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from paper_execution_svc.config import PaperExecutionSettings
from paper_execution_svc.repository import InMemoryPaperPositionManager
from paper_execution_svc.service import PaperExecutionService

pytestmark = pytest.mark.unit

VENUE = "binance-global-perp"


class _FakeBus:
    """Collects what would have gone to NATS."""

    def __init__(self) -> None:
        self.published: list[tuple[str, Any]] = []

    async def publish(self, subject: str, envelope: Any) -> None:
        self.published.append((subject, envelope))

    async def publish_event(self, subject: str, envelope: Any) -> None:
        self.published.append((subject, envelope))


async def _service(monkeypatch: pytest.MonkeyPatch) -> tuple[PaperExecutionService, _FakeBus]:
    bus = _FakeBus()
    monkeypatch.setattr("paper_execution_svc.service.get_nats", lambda: bus)
    store = InMemoryPaperPositionManager()
    # The fill path debits a balance row; in production start() seeds it.
    await store.get_or_create_balance()
    settings = PaperExecutionSettings(fill_probability=1.0)
    return PaperExecutionService(settings, store=store), bus


def _approved_intent(**extra: Any) -> dict[str, Any]:
    """The envelope shape position-sizing publishes for a manual buy."""
    payload: dict[str, Any] = {
        "intent_id": "manual-test-1",
        "symbol": "BTC-USDT",
        "direction": "long",
        "strategy_id": "manual",
        "quantity": "0.0002",
        "notional_value": "15.40",
        "venue": VENUE,
        "risk_checks_passed": [],
        "approved_at": datetime(2026, 8, 22, 12, 0, tzinfo=UTC).isoformat(),
    }
    payload.update(extra)
    return {
        "event_id": "evt-1",
        "trace_id": "trace-1",
        "environment": "paper",
        "payload": payload,
    }


def _position_events(bus: _FakeBus) -> list[dict[str, Any]]:
    out = []
    for subject, envelope in bus.published:
        if "position.updated" not in subject:
            continue
        body = envelope["payload"] if isinstance(envelope, dict) else envelope.payload
        out.append(body)
    return out


async def test_an_approved_intent_actually_opens_a_position(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: this silently rolled back and left the operator flat."""
    svc, bus = await _service(monkeypatch)

    await svc._handle_approved_intent(_approved_intent())

    positions = _position_events(bus)
    assert len(positions) == 1, "the fill published no position.updated — it rolled back"
    assert positions[0]["side"] == "long"
    assert Decimal(str(positions[0]["quantity"])) == Decimal("0.0002")
    assert positions[0]["venue"] == VENUE


async def test_operator_protection_rides_the_fill_to_portfolio_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stop/target/trail must survive the hop portfolio-state reads."""
    svc, bus = await _service(monkeypatch)

    await svc._handle_approved_intent(
        _approved_intent(
            barrier_state={"stop_loss": "73000", "take_profit": "85000"},
            exit_method="trailing_manual",
            trail_distance_bps=300,
        )
    )

    position = _position_events(bus)[0]
    assert position["barrier_state"] == {"stop_loss": "73000", "take_profit": "85000"}
    assert position["exit_method"] == "trailing_manual"
    assert position["trail_distance_bps"] == 300


async def test_an_unprotected_intent_carries_no_protection(monkeypatch: pytest.MonkeyPatch) -> None:
    svc, bus = await _service(monkeypatch)

    await svc._handle_approved_intent(_approved_intent())

    position = _position_events(bus)[0]
    assert position["barrier_state"] is None
    assert position["exit_method"] is None
    assert position["trail_distance_bps"] is None
