"""The signal every evaluator returns."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class StrategySignal:
    """Output of strategy evaluation."""

    strategy_id: str
    strategy_version: str
    symbol: str
    direction: str  # "long", "short", "close_long", "close_short"
    confidence: float
    entry_price: Decimal | None
    stop_loss: Decimal | None
    take_profit: Decimal | None
    rationale: str
