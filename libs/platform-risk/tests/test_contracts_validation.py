"""Validation tests for ``RiskRequest`` field constraints.

Context: a negative ``notional_value`` previously slipped past the risk
engine because every "is it too LARGE" check passed trivially for a
negative input, yielding verdict ``approved``. The right fix is at the
contract layer — economically impossible values never reach the checks.

These tests lock in the invariants:
    * ``quantity`` must be > 0
    * ``notional_value`` must be > 0
    * ``direction`` must be one of the known directional verbs
    * ``symbol`` must be a non-empty upper-case ticker
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from platform_risk.contracts import RiskRequest


def _valid_payload(**overrides: object) -> dict[str, object]:
    """Minimal payload that satisfies every new constraint."""
    base: dict[str, object] = {
        "symbol": "BTCUSDT",
        "direction": "long",
        "strategy_id": "momentum-v1",
        "strategy_version": "1.0.0",
        "quantity": Decimal("0.1"),
        "notional_value": Decimal("6500.00"),
        "environment": "paper",
        "trace_id": "trace-123",
    }
    base.update(overrides)
    return base


@pytest.mark.unit
class TestQuantityConstraint:
    def test_accepts_positive_quantity(self) -> None:
        req = RiskRequest(**_valid_payload(quantity=Decimal("0.001")))
        assert req.quantity == Decimal("0.001")

    def test_rejects_zero_quantity(self) -> None:
        with pytest.raises(ValidationError) as exc:
            RiskRequest(**_valid_payload(quantity=Decimal("0")))
        assert "quantity" in str(exc.value)

    def test_rejects_negative_quantity(self) -> None:
        with pytest.raises(ValidationError) as exc:
            RiskRequest(**_valid_payload(quantity=Decimal("-0.1")))
        assert "quantity" in str(exc.value)


@pytest.mark.unit
class TestNotionalConstraint:
    def test_accepts_positive_notional(self) -> None:
        req = RiskRequest(**_valid_payload(notional_value=Decimal("100")))
        assert req.notional_value == Decimal("100")

    def test_rejects_zero_notional(self) -> None:
        with pytest.raises(ValidationError) as exc:
            RiskRequest(**_valid_payload(notional_value=Decimal("0")))
        assert "notional_value" in str(exc.value)

    def test_rejects_negative_notional(self) -> None:
        """The exact case the risk-rejection drill surfaced."""
        with pytest.raises(ValidationError) as exc:
            RiskRequest(**_valid_payload(notional_value=Decimal("-100")))
        assert "notional_value" in str(exc.value)

    def test_rejects_negative_notional_as_string(self) -> None:
        """The drill sends the payload as JSON; Pydantic coerces strings to Decimal."""
        with pytest.raises(ValidationError) as exc:
            RiskRequest(**_valid_payload(notional_value="-100"))
        assert "notional_value" in str(exc.value)


@pytest.mark.unit
class TestDirectionConstraint:
    """``direction`` must be in the real producer set.

    The strategy-decision-agent emits ``close_long``/``close_short`` in
    addition to ``long``/``short`` (see ``evaluator.py`` and the
    ``SignalIntentCreatedPayload`` docstring). The risk engine's
    ``check_net_exposure`` branches on all four. Rejecting the close
    verbs here would break production flows; accepting arbitrary strings
    is what the drill caught as unsafe.
    """

    @pytest.mark.parametrize(
        "direction",
        ["long", "short", "close_long", "close_short"],
    )
    def test_accepts_known_directions(self, direction: str) -> None:
        req = RiskRequest(**_valid_payload(direction=direction))
        assert req.direction == direction

    @pytest.mark.parametrize(
        "direction",
        ["", "sideways", "chaos", "buy", "sell", "LONG", "Long"],
    )
    def test_rejects_unknown_direction(self, direction: str) -> None:
        with pytest.raises(ValidationError) as exc:
            RiskRequest(**_valid_payload(direction=direction))
        assert "direction" in str(exc.value)


@pytest.mark.unit
class TestSymbolConstraint:
    """Both ``BTCUSDT`` and ``BTC-USDT`` are in production use.

    See ``market-data-svc/src/market_data_svc/config.py`` (default symbol list
    uses hyphens) vs. the drill script which uses the hyphen-less form.
    """

    @pytest.mark.parametrize(
        "symbol",
        ["BTC", "BTCUSDT", "BTC-USDT", "ETH-USDT", "SOL1"],
    )
    def test_accepts_valid_symbols(self, symbol: str) -> None:
        req = RiskRequest(**_valid_payload(symbol=symbol))
        assert req.symbol == symbol

    @pytest.mark.parametrize(
        "symbol",
        ["", "bt", "BT", "btcusdt", "BTC/USDT", "BTC USDT", "BTC!"],
    )
    def test_rejects_invalid_symbols(self, symbol: str) -> None:
        with pytest.raises(ValidationError) as exc:
            RiskRequest(**_valid_payload(symbol=symbol))
        assert "symbol" in str(exc.value)
