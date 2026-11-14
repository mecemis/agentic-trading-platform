"""Core domain models shared across services."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AgentDecision(BaseModel):
    """Record of a decision made by an AI agent.

    Every autonomous action must produce an AgentDecision for
    auditability and explainability.
    """

    model_config = {"frozen": True}

    agent_id: str = Field(description="Unique identifier of the deciding agent.")
    agent_version: str = Field(description="Semantic version of the agent code.")
    decision_type: str = Field(
        description="Category of decision, e.g. 'trade_intent', 'risk_override'.",
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Agent's self-assessed confidence in this decision.",
    )
    inputs_summary: dict[str, Any] = Field(
        default_factory=dict,
        description="Summary of inputs that led to this decision.",
    )
    explanation: str = Field(
        description="Human-readable explanation of the reasoning.",
    )
    alternatives_considered: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Other options the agent evaluated and rejected.",
    )
    trace_id: str = Field(description="Distributed trace identifier.")
    timestamp: datetime = Field(description="UTC timestamp of the decision.")
