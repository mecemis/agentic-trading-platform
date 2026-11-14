"""Order lifecycle event payloads."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class OrderCreatedPayload(BaseModel):
    """Emitted when an order is submitted to the exchange or paper engine."""

    model_config = {"frozen": True}

    order_id: str
    intent_id: str
    symbol: str
    side: str = Field(description="buy | sell")
    order_type: str = Field(description="market | limit | stop_market | stop_limit")
    quantity: Decimal = Field(ge=0)
    price: Decimal | None = None
    stop_price: Decimal | None = None
    strategy_id: str
    environment: str
    created_at: datetime


class OrderFilledPayload(BaseModel):
    """Emitted when an order is fully or partially filled."""

    model_config = {"frozen": True}

    order_id: str
    intent_id: str
    symbol: str
    side: str
    filled_quantity: Decimal = Field(ge=0)
    remaining_quantity: Decimal = Field(ge=0)
    fill_price: Decimal = Field(ge=0)
    commission: Decimal = Field(ge=0)
    commission_asset: str = ""
    strategy_id: str
    environment: str
    filled_at: datetime


class OrderTerminalPayload(BaseModel):
    """Emitted when an order reaches a terminal state (cancelled, rejected, expired)."""

    model_config = {"frozen": True}

    order_id: str
    intent_id: str
    symbol: str
    side: str
    terminal_status: str = Field(description="cancelled | rejected | expired")
    reason: str = ""
    strategy_id: str
    environment: str
    terminated_at: datetime
