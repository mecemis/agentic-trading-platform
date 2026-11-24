"""Tests for event envelope and payload models."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from platform_events.envelope import EventEnvelope
from platform_events.payloads.market import CandleClosedPayload
from platform_events.payloads.signals import SignalIntentCreatedPayload
from platform_events.subjects import Subjects


@pytest.mark.unit
class TestEventEnvelope:
    """Event envelope validation."""

    def test_create_valid_envelope(self) -> None:
        env = EventEnvelope(
            event_id="test-123",
            event_type="market.candle.closed",
            timestamp=datetime.now(UTC),
            source="test",
            version="1.0.0",
            trace_id="trace-456",
            environment="paper",
            payload={"symbol": "BTC-USDT"},
        )
        assert env.event_id == "test-123"
        assert env.environment == "paper"
        assert env.causation_id is None

    def test_envelope_rejects_invalid_environment(self) -> None:
        with pytest.raises(Exception):
            EventEnvelope(
                event_id="test-123",
                event_type="market.candle.closed",
                timestamp=datetime.now(UTC),
                source="test",
                version="1.0.0",
                trace_id="trace-456",
                environment="invalid",
                payload={},
            )


@pytest.mark.unit
class TestSubjects:
    """NATS subject formatting."""

    def test_candle_closed_format(self) -> None:
        subject = Subjects.CANDLE_CLOSED.format(symbol="BTC-USDT", interval="1m")
        assert subject == "market.candle.closed.BTC-USDT.1m"

    def test_intent_created_with_env(self) -> None:
        subject = Subjects.INTENT_CREATED.format(env="paper", symbol="ETH-USDT")
        assert subject == "signals.paper.intent.created.ETH-USDT"

    def test_intent_created_live_vs_paper(self) -> None:
        live = Subjects.INTENT_CREATED.format(env="shadow", symbol="BTC-USDT")
        paper = Subjects.INTENT_CREATED.format(env="paper", symbol="BTC-USDT")
        assert live != paper  # Subject-level environment isolation


@pytest.mark.unit
class TestPayloads:
    """Event payload model validation."""

    def test_candle_payload(self) -> None:
        now = datetime.now(UTC)
        payload = CandleClosedPayload(
            exchange="binance",
            symbol="BTC-USDT",
            interval="1m",
            open=Decimal("65000.00"),
            high=Decimal("65100.00"),
            low=Decimal("64900.00"),
            close=Decimal("65050.00"),
            volume=Decimal("123.45"),
            quote_volume=Decimal("8023672.50"),
            trade_count=1500,
            open_time=now,
            close_time=now,
        )
        assert payload.symbol == "BTC-USDT"

    def test_intent_payload(self) -> None:
        payload = SignalIntentCreatedPayload(
            intent_id="intent-abc",
            symbol="BTC-USDT",
            direction="long",
            strategy_id="momentum-v1",
            strategy_version="1.0.0",
            agent_id="strategy-decision-agent",
            confidence=0.75,
            time_horizon="intraday",
            urgency="immediate",
            created_at=datetime.now(UTC),
        )
        assert payload.direction == "long"
