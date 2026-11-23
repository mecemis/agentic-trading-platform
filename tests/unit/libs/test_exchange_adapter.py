"""Tests for the mock exchange adapter."""

from __future__ import annotations

from decimal import Decimal

import pytest

from platform_models.exchange import MockExchangeAdapter, OrderRequest


@pytest.mark.unit
@pytest.mark.asyncio
class TestMockExchangeAdapter:
    """MockExchangeAdapter provides deterministic order execution for tests."""

    async def test_market_order_fills_instantly(self) -> None:
        adapter = MockExchangeAdapter(default_fill_price=Decimal("65000.00"))
        request = OrderRequest(
            symbol="BTC-USDT",
            side="buy",
            order_type="market",
            quantity=Decimal("0.1"),
            strategy_id="test-v1",
        )
        result = await adapter.submit_order(request)
        assert result.status == "filled"
        assert result.filled_quantity == Decimal("0.1")
        assert result.avg_fill_price is not None

    async def test_buy_creates_long_position(self) -> None:
        adapter = MockExchangeAdapter()
        request = OrderRequest(
            symbol="BTC-USDT",
            side="buy",
            order_type="market",
            quantity=Decimal("0.5"),
        )
        await adapter.submit_order(request)
        positions = await adapter.get_positions()
        assert len(positions) == 1
        assert positions[0].side == "long"
        assert positions[0].quantity == Decimal("0.5")

    async def test_balance_decreases_after_buy(self) -> None:
        adapter = MockExchangeAdapter(initial_balance=Decimal("100000.00"))
        request = OrderRequest(
            symbol="BTC-USDT",
            side="buy",
            order_type="market",
            quantity=Decimal("1.0"),
        )
        await adapter.submit_order(request)
        balance = await adapter.get_balance()
        assert balance.available_balance < Decimal("100000.00")

    async def test_set_fill_price(self) -> None:
        adapter = MockExchangeAdapter()
        adapter.set_fill_price("ETH-USDT", Decimal("3500.00"))
        request = OrderRequest(
            symbol="ETH-USDT",
            side="buy",
            order_type="market",
            quantity=Decimal("10.0"),
        )
        result = await adapter.submit_order(request)
        assert result.avg_fill_price is not None
        # Should be close to 3500 (with slippage)
        assert abs(result.avg_fill_price - Decimal("3500")) < Decimal("10")
