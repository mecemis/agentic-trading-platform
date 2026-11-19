"""Tests for the watchdog closer — pure intent-builders."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from portfolio_state_svc.watchdog.closer import (
    build_approved_payload,
    build_close_request,
)
from portfolio_state_svc.watchdog.models import OpenPositionView

_NOW = datetime(2026, 4, 29, 12, 0, 0, tzinfo=UTC)


def _pos(
    *,
    side: str = "long",
    quantity: float = 1.0,
    avg_entry_price: float = 100.0,
    current_price: float = 110.0,
) -> OpenPositionView:
    return OpenPositionView(
        environment="paper",
        venue="binance-global-perp",
        symbol="BTC-USDT",
        strategy_id="s1",
        side=side,
        quantity=quantity,
        avg_entry_price=avg_entry_price,
        current_price=current_price,
        unrealized_pnl=0.0,
        opened_at=_NOW - timedelta(hours=2),
        updated_at=_NOW,
    )


@pytest.mark.unit
def test_build_close_request_long_uses_close_long() -> None:
    req = build_close_request(position=_pos(side="long"), trace_id="t1")
    assert req.direction == "close_long"
    assert req.quantity == Decimal("1.0")
    assert req.notional_value == Decimal("110.0")
    assert req.environment == "paper"
    assert req.symbol == "BTC-USDT"
    assert req.strategy_id == "s1"
    assert req.trace_id == "t1"


@pytest.mark.unit
def test_build_close_request_short_uses_close_short() -> None:
    req = build_close_request(position=_pos(side="short"), trace_id="t1")
    assert req.direction == "close_short"


@pytest.mark.unit
def test_build_close_request_falls_back_to_avg_entry_when_current_zero() -> None:
    req = build_close_request(
        position=_pos(current_price=0.0, avg_entry_price=95.0),
        trace_id="t1",
    )
    assert req.notional_value == Decimal("95.0")


@pytest.mark.unit
def test_build_close_request_raises_on_zero_quantity() -> None:
    with pytest.raises(ValueError, match="zero-quantity"):
        build_close_request(position=_pos(quantity=0.0), trace_id="t1")


@pytest.mark.unit
def test_build_close_request_raises_on_flat_side() -> None:
    with pytest.raises(ValueError, match="side"):
        build_close_request(position=_pos(side="flat"), trace_id="t1")


@pytest.mark.unit
def test_build_close_request_raises_on_zero_notional() -> None:
    with pytest.raises(ValueError, match="zero notional"):
        build_close_request(
            position=_pos(current_price=0.0, avg_entry_price=0.0),
            trace_id="t1",
        )


@pytest.mark.unit
def test_build_approved_payload_populates_all_fields() -> None:
    req = build_close_request(position=_pos(), trace_id="t1")
    payload = build_approved_payload(
        request=req,
        intent_id="intent-abc",
        risk_checks_passed=["max_concurrent_positions"],
        now=_NOW,
    )
    assert payload.intent_id == "intent-abc"
    assert payload.symbol == "BTC-USDT"
    assert payload.direction == "close_long"
    assert payload.strategy_id == "s1"
    assert payload.quantity == Decimal("1.0")
    assert payload.notional_value == Decimal("110.0")
    assert payload.risk_checks_passed == ["max_concurrent_positions"]
    assert payload.approved_at == _NOW
