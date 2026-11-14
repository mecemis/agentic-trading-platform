"""Governance event payloads."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class StrategyPromotedPayload(BaseModel):
    """Emitted when a strategy advances through the promotion pipeline."""

    model_config = {"frozen": True}

    strategy_id: str
    strategy_version: str
    from_stage: str = Field(description="Previous promotion stage.")
    to_stage: str = Field(description="New promotion stage.")
    promoted_by: str = Field(description="Agent or human who triggered the promotion.")
    evidence: dict[str, Any] = Field(
        default_factory=dict,
        description="Supporting metrics and backtest results.",
    )
    promoted_at: datetime


class OverrideExecutedPayload(BaseModel):
    """Emitted when a human operator executes a manual override."""

    model_config = {"frozen": True}

    override_id: str
    override_type: str = Field(
        description="e.g. kill_switch, force_close, parameter_change",
    )
    target: str = Field(description="Strategy, position, or system component targeted.")
    parameters: dict[str, Any] = Field(default_factory=dict)
    reason: str
    executed_by: str
    executed_at: datetime
