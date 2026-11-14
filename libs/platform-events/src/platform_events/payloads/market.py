"""Market data event payloads."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class CandleClosedPayload(BaseModel):
    """Emitted when a candle closes for a given symbol and interval."""

    model_config = {"frozen": True}

    symbol: str = Field(description="Trading pair, e.g. BTC-USDT.")
    interval: str = Field(description="Candle interval, e.g. 1m, 5m, 1h.")
    open: Decimal = Field(ge=0, description="Open price.")
    high: Decimal = Field(ge=0, description="High price.")
    low: Decimal = Field(ge=0, description="Low price.")
    close: Decimal = Field(ge=0, description="Close price.")
    volume: Decimal = Field(ge=0, description="Base asset volume.")
    quote_volume: Decimal = Field(ge=0, description="Quote asset volume.")
    trade_count: int = Field(ge=0, description="Number of trades in the candle.")
    open_time: datetime = Field(description="Candle open time (UTC).")
    close_time: datetime = Field(description="Candle close time (UTC).")
    exchange: str = Field(description="Source exchange identifier.")


class TickerUpdatedPayload(BaseModel):
    """Emitted on each ticker update for a symbol."""

    model_config = {"frozen": True}

    symbol: str
    bid: Decimal = Field(ge=0)
    ask: Decimal = Field(ge=0)
    last: Decimal = Field(ge=0)
    volume_24h: Decimal = Field(ge=0)
    change_24h_pct: Decimal
    exchange: str
    timestamp: datetime


class OrderBookSnapshotPayload(BaseModel):
    """Periodic order-book depth snapshot."""

    model_config = {"frozen": True}

    symbol: str
    bids: list[tuple[Decimal, Decimal]] = Field(
        description="List of (price, quantity) bid levels.",
    )
    asks: list[tuple[Decimal, Decimal]] = Field(
        description="List of (price, quantity) ask levels.",
    )
    depth: int = Field(ge=1, description="Number of levels captured.")
    exchange: str
    timestamp: datetime


class FundingUpdatedPayload(BaseModel):
    """Funding-rate update for perpetual contracts."""

    model_config = {"frozen": True}

    symbol: str
    funding_rate: Decimal
    next_funding_time: datetime
    exchange: str
    timestamp: datetime


class ExchangeHealthPayload(BaseModel):
    """Health / connectivity status for an exchange connection."""

    model_config = {"frozen": True}

    exchange: str
    status: Literal["healthy", "degraded", "down"]
    latency_ms: int = Field(ge=0)
    error: str | None = None
    timestamp: datetime
