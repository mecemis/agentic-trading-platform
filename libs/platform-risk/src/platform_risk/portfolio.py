"""Portfolio-level analytics and exposure models."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class AssetExposure(BaseModel):
    """Exposure breakdown for a single asset across all strategies."""

    symbol: str
    net_quantity: Decimal
    net_notional: Decimal
    weight: float = Field(ge=0.0, le=1.0, description="Fraction of total portfolio")
    strategy_count: int = 0


class StrategyExposure(BaseModel):
    """Exposure and allocation info for a single strategy."""

    strategy_id: str
    allocated_weight: float = Field(ge=0.0, le=1.0)
    current_weight: float = Field(ge=0.0, le=1.0)
    position_count: int = 0
    pnl_contribution: Decimal = Decimal("0")


class PortfolioAnalytics(BaseModel):
    """Pre-computed portfolio analytics, cached every ~30 seconds.

    Used by Tier-2 risk checks and the portfolio dashboard.
    """

    # Exposure
    gross_exposure: Decimal = Decimal("0")
    net_exposure: Decimal = Decimal("0")
    long_exposure: Decimal = Decimal("0")
    short_exposure: Decimal = Decimal("0")
    net_exposure_ratio: float = 0.0

    # Concentration
    concentration_hhi: float = Field(
        default=0.0,
        description="Herfindahl-Hirschman Index; 0=diversified, 1=concentrated",
    )
    max_asset_weight: float = 0.0

    # Correlation
    correlation_avg: float = 0.0

    # Risk
    estimated_var_1d: Decimal = Decimal("0")

    # Strategy counts
    active_strategies: int = 0
    active_positions: int = 0

    # Hedge state
    hedge_count: int = 0
    hedge_ratio: float = 0.0
    total_hedge_cost_24h: Decimal = Decimal("0")

    # Per-asset breakdown (populated on demand, not always cached)
    asset_exposures: list[AssetExposure] = Field(default_factory=list)
    strategy_exposures: list[StrategyExposure] = Field(default_factory=list)

    # Metadata
    computed_at: datetime = Field(default_factory=datetime.utcnow)  # clock-ban-allow: leaf model default_factory
