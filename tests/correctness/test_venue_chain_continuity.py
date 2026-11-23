"""Correctness invariant: a venue is never dropped between hops.

Multi-venue V1. The whole point of putting venue on the intent chain is that
the venue the *operator* (or strategy) chose is the venue execution honours.
That guarantee is only as strong as its weakest hop: one payload construction
that forgets to forward the field silently reverts the platform to
"executes wherever live-exec happens to point" — which is exactly the bug
class that made a futures-testnet balance look like real spot money.

These tests are deliberately structural (every payload in the chain has the
field, and every field survives a round-trip) rather than mocking each service:
a new payload added to the chain without a venue fails here on day one, before
anyone wires a producer to it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from platform_events.payloads.signals import (
    SignalIntentApprovedPayload,
    SignalIntentCreatedPayload,
    SignalIntentRejectedPayload,
    SignalIntentSizedPayload,
)
from platform_models.venue import VENUE_BINANCE_TR_SPOT
from platform_risk.contracts import RiskRequest

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 8, 8, 12, 0, tzinfo=UTC)

#: Deliberately NOT the default venue: a test that passes with the legacy
#: default would also pass if the field were silently dropped everywhere.
_VENUE = VENUE_BINANCE_TR_SPOT


def _created(**overrides: object) -> SignalIntentCreatedPayload:
    base: dict[str, object] = {
        "intent_id": "i-1",
        "symbol": "BTC-USDT",
        "direction": "long",
        "urgency": "immediate",
        "time_horizon": "intraday",
        "strategy_id": "s-1",
        "strategy_version": "1.0.0",
        "agent_id": "a-1",
        "confidence": 0.9,
        "venue": _VENUE,
        "created_at": _NOW,
    }
    base.update(overrides)
    return SignalIntentCreatedPayload(**base)  # type: ignore[arg-type]


def test_every_intent_payload_in_the_chain_carries_venue() -> None:
    """created → sized → approved/rejected. A hop without the field cannot
    forward it, and the chain is only as strong as its weakest link."""
    for model in (
        SignalIntentCreatedPayload,
        SignalIntentSizedPayload,
        SignalIntentApprovedPayload,
        SignalIntentRejectedPayload,
    ):
        assert "venue" in model.model_fields, f"{model.__name__} cannot carry a venue"


def test_risk_request_carries_venue() -> None:
    """The risk engine must be able to see which book it is approving onto."""
    assert "venue" in RiskRequest.model_fields


def test_venue_defaults_to_none_so_pre_1_2_events_still_deserialize() -> None:
    """A required venue would reject every in-flight message during a rolling
    restart — the field is additive on purpose."""
    payload = SignalIntentApprovedPayload(
        intent_id="i-1",
        symbol="BTC-USDT",
        direction="long",
        strategy_id="s-1",
        quantity=Decimal("1"),
        notional_value=Decimal("100"),
        approved_at=_NOW,
    )
    assert payload.venue is None


def test_venue_survives_json_round_trip() -> None:
    """Payloads cross NATS as JSON; a field that does not round-trip is a
    field that is dropped in production but not in unit tests."""
    created = _created()
    revived = SignalIntentCreatedPayload.model_validate(created.model_dump(mode="json"))
    assert revived.venue == _VENUE


def test_approved_payload_preserves_a_non_default_venue() -> None:
    approved = SignalIntentApprovedPayload(
        intent_id="i-1",
        symbol="BTC-USDT",
        direction="long",
        strategy_id="s-1",
        quantity=Decimal("1"),
        notional_value=Decimal("100"),
        venue=_VENUE,
        approved_at=_NOW,
    )
    assert SignalIntentApprovedPayload.model_validate(approved.model_dump(mode="json")).venue == _VENUE


def test_rejected_payload_records_the_venue_too() -> None:
    """A rejected intent is an audit record: 'which venue did we refuse?' has
    to be answerable after the fact."""
    rejected = SignalIntentRejectedPayload(
        intent_id="i-1",
        symbol="BTC-USDT",
        direction="long",
        strategy_id="s-1",
        rejection_reason="max_exposure",
        venue=_VENUE,
        rejected_at=_NOW,
    )
    assert rejected.venue == _VENUE
