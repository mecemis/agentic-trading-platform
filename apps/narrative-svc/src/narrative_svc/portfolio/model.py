"""Paper portfolio types.

A suggested thematic spot portfolio: a fixed core (BTC/ETH) plus risk-tier-
filtered, score-weighted, capped satellite positions. Advisory only — these are
suggestions a human approves; nothing here executes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from narrative_svc.scoring.model import RiskTier


@dataclass(frozen=True)
class PortfolioTemplate:
    name: str
    core: dict[str, float]  # fixed core token_id -> weight (e.g. {"bitcoin": 0.4})
    max_positions: int  # max satellite positions
    max_weight_per_token: float  # cap on a single satellite (of total)
    allowed_risk_tiers: frozenset[RiskTier]


@dataclass(frozen=True)
class Position:
    token_id: str
    symbol: str | None
    weight: float
    kind: str  # "core" | "satellite"
    risk_tier: str | None = None
    score: float | None = None


@dataclass(frozen=True)
class Portfolio:
    template: str
    positions: list[Position]
    as_of: datetime
