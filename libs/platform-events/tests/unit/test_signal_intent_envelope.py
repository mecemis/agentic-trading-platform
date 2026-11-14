"""Test SignalIntentCreatedPayload extensions for the order-management architecture.

Phase 1 adds two optional fields:
- leverage: per-position leverage requested by strategy-decision-agent (0.1–20.0)
- exit_method: enum string for exit logic (trailing_with_signal_flip, fixed_sl_tp, ...)
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from platform_events.payloads.signals import SignalIntentCreatedPayload


def _base_payload_kwargs() -> dict:
    """Common required fields for SignalIntentCreatedPayload."""
    return {
        "intent_id": "intent-test-1",
        "symbol": "BTC-USDT",
        "direction": "long",
        "urgency": "immediate",
        "time_horizon": "intraday",
        "strategy_id": "tsmom-btc-v1-mop-v1",
        "strategy_version": "1.0.0",
        "agent_id": "strategy-decision-agent",
        "confidence": 0.85,
        "created_at": datetime.now(UTC),
    }


def test_signal_intent_carries_leverage_and_exit_method():
    p = SignalIntentCreatedPayload(
        **_base_payload_kwargs(),
        leverage=7.5,
        exit_method="trailing_with_signal_flip",
    )
    assert p.leverage == 7.5
    assert p.exit_method == "trailing_with_signal_flip"


def test_signal_intent_leverage_and_exit_method_optional():
    """Existing strategies that don't set these fields should still construct fine."""
    p = SignalIntentCreatedPayload(**_base_payload_kwargs())
    assert p.leverage is None
    assert p.exit_method is None


def test_signal_intent_serializes_with_new_fields():
    p = SignalIntentCreatedPayload(
        **_base_payload_kwargs(),
        leverage=10.0,
        exit_method="trailing_with_signal_flip",
    )
    dumped = p.model_dump()
    assert dumped["leverage"] == 10.0
    assert dumped["exit_method"] == "trailing_with_signal_flip"


def test_signal_intent_leverage_bounds():
    """leverage must be in [0.1, 20.0]."""
    with pytest.raises(ValidationError):
        SignalIntentCreatedPayload(**_base_payload_kwargs(), leverage=0.05)
    with pytest.raises(ValidationError):
        SignalIntentCreatedPayload(**_base_payload_kwargs(), leverage=21.0)
    # Boundary values OK
    SignalIntentCreatedPayload(**_base_payload_kwargs(), leverage=0.1)
    SignalIntentCreatedPayload(**_base_payload_kwargs(), leverage=20.0)


def test_signal_intent_created_carries_trailing_fields():
    """Phase 2: trail_atr_mult and atr_at_entry flow through SignalIntentCreatedPayload."""
    from datetime import datetime

    from platform_events.payloads.signals import SignalIntentCreatedPayload

    p = SignalIntentCreatedPayload(
        intent_id="phase2-test-1",
        symbol="BTC-USDT",
        direction="long",
        urgency="immediate",
        time_horizon="intraday",
        strategy_id="tsmom-btc-v1-mop-v1",
        strategy_version="1.0.0",
        agent_id="strategy-decision-agent",
        confidence=0.85,
        exit_method="trailing_with_signal_flip",
        trail_atr_mult=2.0,
        atr_at_entry=Decimal("1950.00"),
        created_at=datetime.now(UTC),
    )
    assert p.trail_atr_mult == 2.0
    assert p.atr_at_entry == Decimal("1950.00")
    dumped = p.model_dump(mode="json")
    assert dumped["trail_atr_mult"] == 2.0
    assert dumped["atr_at_entry"] == "1950.00"


def test_signal_intent_sized_forwards_trailing_fields():
    from datetime import datetime

    from platform_events.payloads.signals import SignalIntentSizedPayload

    p = SignalIntentSizedPayload(
        intent_id="phase2-test-2",
        symbol="BTC-USDT",
        direction="long",
        strategy_id="tsmom-btc-v1-mop-v1",
        quantity=Decimal("0.003"),
        notional_value=Decimal("234"),
        risk_per_trade_pct=Decimal("0.01"),
        sizing_method="fixed_fractional",
        trail_atr_mult=2.0,
        atr_at_entry=Decimal("1950.00"),
        sized_at=datetime.now(UTC),
    )
    assert p.trail_atr_mult == 2.0
    assert p.atr_at_entry == Decimal("1950.00")


def test_signal_intent_approved_forwards_trailing_fields():
    from datetime import datetime

    from platform_events.payloads.signals import SignalIntentApprovedPayload

    p = SignalIntentApprovedPayload(
        intent_id="phase2-test-3",
        symbol="BTC-USDT",
        direction="long",
        strategy_id="tsmom-btc-v1-mop-v1",
        quantity=Decimal("0.003"),
        notional_value=Decimal("234"),
        trail_atr_mult=2.0,
        atr_at_entry=Decimal("1950.00"),
        approved_at=datetime.now(UTC),
    )
    assert p.trail_atr_mult == 2.0
    assert p.atr_at_entry == Decimal("1950.00")


def test_existing_payloads_still_construct_without_new_fields():
    """Backward compat: existing payload construction sites without these fields still work."""
    from datetime import datetime

    from platform_events.payloads.signals import SignalIntentApprovedPayload, SignalIntentCreatedPayload

    p1 = SignalIntentCreatedPayload(
        intent_id="legacy-1",
        symbol="BTC-USDT",
        direction="long",
        urgency="immediate",
        time_horizon="intraday",
        strategy_id="legacy",
        strategy_version="1.0.0",
        agent_id="strategy-decision-agent",
        confidence=0.5,
        created_at=datetime.now(UTC),
    )
    assert p1.trail_atr_mult is None
    assert p1.atr_at_entry is None

    p2 = SignalIntentApprovedPayload(
        intent_id="legacy-2",
        symbol="BTC-USDT",
        direction="long",
        strategy_id="legacy",
        quantity=Decimal("0.003"),
        notional_value=Decimal("234"),
        approved_at=datetime.now(UTC),
    )
    assert p2.trail_atr_mult is None
    assert p2.atr_at_entry is None
