"""Test data factories for creating valid event envelopes with sensible defaults."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from platform_events.envelope import EventEnvelope, TradingEnv


def _utcnow() -> datetime:
    return datetime.now(UTC)  # clock-ban-allow: test factory infra, not service code


def _uuid() -> str:
    return str(uuid.uuid4())


def make_candle_event(
    *,
    symbol: str = "BTC-USDT",
    interval: str = "1m",
    exchange: str = "binance",
    close: Decimal = Decimal("65000.00"),
    volume: Decimal = Decimal("123.45"),
    environment: TradingEnv = "paper",
    **overrides: Any,
) -> EventEnvelope:
    """Create a CandleClosed event envelope with sensible defaults."""
    now = _utcnow()
    payload = {
        "exchange": exchange,
        "symbol": symbol,
        "interval": interval,
        "open": str(close - Decimal("100")),
        "high": str(close + Decimal("50")),
        "low": str(close - Decimal("150")),
        "close": str(close),
        "volume": str(volume),
        "quote_volume": str(volume * close),
        "trade_count": 1500,
        "candle_open_time": now.isoformat(),
        "candle_close_time": now.isoformat(),
        **overrides,
    }
    return EventEnvelope(
        event_id=_uuid(),
        event_type="market.candle.closed",
        timestamp=now,
        source="test-factory",
        version="1.0.0",
        trace_id=_uuid(),
        environment=environment,
        payload=payload,
    )


def make_intent_event(
    *,
    symbol: str = "BTC-USDT",
    direction: str = "long",
    strategy_id: str = "test-strategy-v1",
    environment: TradingEnv = "paper",
    **overrides: Any,
) -> EventEnvelope:
    """Create a SignalIntentCreated event envelope."""
    now = _utcnow()
    payload = {
        "symbol": symbol,
        "direction": direction,
        "strategy_id": strategy_id,
        "strategy_version": "1.0.0",
        "entry_price_target": None,
        "stop_loss": None,
        "take_profit": None,
        "time_horizon": "intraday",
        "urgency": "immediate",
        "agent_decision": {
            "agent_id": "test-strategy-agent",
            "agent_version": "1.0.0",
            "decision_type": "signal_intent",
            "confidence": 0.75,
            "inputs_summary": {},
            "explanation": "Test intent",
            "alternatives_considered": [],
            "trace_id": _uuid(),
            "timestamp": now.isoformat(),
        },
        **overrides,
    }
    return EventEnvelope(
        event_id=_uuid(),
        event_type="signals.intent.created",
        timestamp=now,
        source="test-factory",
        version="1.0.0",
        trace_id=_uuid(),
        environment=environment,
        payload=payload,
    )


def make_order_event(
    *,
    symbol: str = "BTC-USDT",
    side: str = "buy",
    quantity: Decimal = Decimal("0.1"),
    strategy_id: str = "test-strategy-v1",
    environment: TradingEnv = "paper",
    **overrides: Any,
) -> EventEnvelope:
    """Create an OrderCreated event envelope."""
    now = _utcnow()
    payload = {
        "internal_order_id": _uuid(),
        "exchange_order_id": None,
        "symbol": symbol,
        "side": side,
        "order_type": "market",
        "quantity": str(quantity),
        "price": None,
        "strategy_id": strategy_id,
        **overrides,
    }
    return EventEnvelope(
        event_id=_uuid(),
        event_type="orders.created",
        timestamp=now,
        source="test-factory",
        version="1.0.0",
        trace_id=_uuid(),
        environment=environment,
        payload=payload,
    )


def make_position_event(
    *,
    symbol: str = "BTC-USDT",
    side: str = "long",
    quantity: Decimal = Decimal("0.1"),
    avg_entry_price: Decimal = Decimal("65000.00"),
    environment: TradingEnv = "paper",
    **overrides: Any,
) -> EventEnvelope:
    """Create a PositionUpdated event envelope."""
    now = _utcnow()
    current_price = avg_entry_price + Decimal("100")
    unrealized = (current_price - avg_entry_price) * quantity
    payload = {
        "symbol": symbol,
        "side": side,
        "quantity": str(quantity),
        "avg_entry_price": str(avg_entry_price),
        "current_price": str(current_price),
        "unrealized_pnl": str(unrealized),
        "realized_pnl": "0",
        **overrides,
    }
    return EventEnvelope(
        event_id=_uuid(),
        event_type="portfolio.position.updated",
        timestamp=now,
        source="test-factory",
        version="1.0.0",
        trace_id=_uuid(),
        environment=environment,
        payload=payload,
    )
