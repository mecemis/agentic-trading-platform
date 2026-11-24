"""Test PortfolioPosition ORM model extensions for the order-management architecture.

Phase 1 adds three nullable columns:
- exit_method: str | None
- leverage_used: Decimal | None
- trailing_stop_state: dict | None (JSONB)

Maps to columns added by migration 0022.
"""

from decimal import Decimal

from portfolio_state_svc.models import PortfolioPosition


def test_position_has_new_columns():
    pos = PortfolioPosition(
        environment="shadow",
        strategy_id="example-tsmom-v1-mop-v1",
        symbol="BTC-USDT",
        quantity=Decimal("0.003"),
        exit_method="trailing_with_signal_flip",
        leverage_used=Decimal("7.5"),
        trailing_stop_state={
            "high_water_mark": "78500.00",
            "trail_atr_mult": 2.0,
            "current_trail_price": "76930.00",
            "activated_at_iso": "2026-05-18T12:00:00Z",
        },
    )
    assert pos.exit_method == "trailing_with_signal_flip"
    assert pos.leverage_used == Decimal("7.5")
    assert pos.trailing_stop_state["high_water_mark"] == "78500.00"


def test_position_new_columns_nullable():
    """Existing positions without these fields should still construct."""
    pos = PortfolioPosition(
        environment="paper",
        strategy_id="legacy-strategy",
        symbol="ETH-USDT",
        quantity=Decimal("1.0"),
    )
    assert pos.exit_method is None
    assert pos.leverage_used is None
    assert pos.trailing_stop_state is None
