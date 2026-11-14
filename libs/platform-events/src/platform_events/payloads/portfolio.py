"""Portfolio event payloads."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class PositionUpdatedPayload(BaseModel):
    """Emitted when a position is opened, modified, or closed."""

    model_config = {"frozen": True}

    position_id: str
    symbol: str
    side: str = Field(description="long | short | flat")
    quantity: Decimal
    entry_price: Decimal = Field(ge=0)
    current_price: Decimal = Field(ge=0)
    unrealised_pnl: Decimal
    realised_pnl: Decimal
    strategy_id: str
    environment: str
    # Multi-venue V3. Which venue's book this position belongs to — a canonical
    # id from ``platform_models.venue``. portfolio-state keys positions by it
    # (invariant #6 amended to (environment, venue, symbol, strategy_id)), so a
    # fill that does not name its venue cannot be attributed to one. ``None``
    # means unspecified and is read as the deployment's legacy venue, which is
    # what every pre-1.3 event implicitly meant.
    venue: str | None = None
    # Forwarded from the upstream intent.approved envelope on position
    # OPEN events (side != "flat"). On modify/close events execution
    # services typically pass None — the persisted barrier_state from
    # the open is what matters; portfolio-state-svc preserves it.
    # See SignalIntentCreatedPayload.barrier_state for the schema.
    barrier_state: dict[str, Any] | None = None
    # Phase 2 of order-management architecture. Forwarded by execution
    # services from the upstream intent.approved envelope on position
    # OPEN events. None on modify/close events; the persisted
    # trailing_stop_state from the open is what matters.
    exit_method: str | None = None
    trail_atr_mult: float | None = None
    atr_at_entry: Decimal | None = None
    # Proportional alternative to the ATR pair above: trail this many basis
    # points behind the high-water mark (200 = 2%). Manual operator orders use
    # it because they have no ATR to trail against. When both are present the
    # bps distance wins. See SignalIntentCreatedPayload.trail_distance_bps.
    trail_distance_bps: int | None = None
    updated_at: datetime


class BalanceUpdatedPayload(BaseModel):
    """Emitted when the account balance changes."""

    model_config = {"frozen": True}

    total_equity: Decimal
    available_balance: Decimal
    margin_used: Decimal
    unrealised_pnl: Decimal
    realised_pnl_today: Decimal
    environment: str
    updated_at: datetime


class PortfolioAnalyticsUpdatedPayload(BaseModel):
    """Emitted when portfolio-level analytics are recomputed."""

    model_config = {"frozen": True}

    gross_exposure: Decimal
    net_exposure: Decimal
    long_exposure: Decimal
    short_exposure: Decimal
    net_exposure_ratio: Decimal
    concentration_hhi: Decimal
    max_asset_weight: Decimal
    correlation_avg: float
    estimated_var_1d: Decimal
    active_strategies: int = Field(ge=0)
    active_positions: int = Field(ge=0)
    hedge_count: int = Field(ge=0)
    hedge_ratio: Decimal
    total_hedge_cost_24h: Decimal
    environment: str
    computed_at: datetime


class AllocationBudgetUpdatedPayload(BaseModel):
    """Emitted when a strategy's allocation budget changes."""

    model_config = {"frozen": True}

    strategy_id: str
    allocated_weight: Decimal
    current_weight: Decimal
    max_weight: Decimal
    utilisation_pct: Decimal
    environment: str
    updated_at: datetime
