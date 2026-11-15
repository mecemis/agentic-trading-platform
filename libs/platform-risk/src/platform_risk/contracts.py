"""Risk engine request/response contracts and check definitions."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

RiskVerdict = Literal["approved", "rejected", "modified"]

# The canonical directional verbs that flow through the sizing → risk →
# execution chain. ``check_net_exposure`` in ``risk-engine-svc`` branches
# on all four; accepting anything else was the foot-gun that let a
# negative-notional request pass the "is it too LARGE" checks.
RiskDirection = Literal["long", "short", "close_long", "close_short"]


class RiskCheckResult(BaseModel):
    """Result of a single risk check."""

    check_name: str
    passed: bool
    reason: str | None = None
    current_value: float | None = None
    threshold_value: float | None = None


class RiskRequest(BaseModel):
    """Inbound request to the risk engine for trade approval.

    Contract-level invariants (enforced by Pydantic, so a malformed
    payload is rejected at the FastAPI boundary with HTTP 422 before it
    can reach the check functions):

        * ``symbol``          — upper-case alphanumerics with optional
                                hyphen separators (e.g. ``BTCUSDT``,
                                ``BTC-USDT``). Both forms are in use in
                                the platform today.
        * ``direction``       — one of the four canonical verbs.
        * ``quantity``        — strictly positive. A zero or negative
                                quantity has no economic meaning.
        * ``notional_value``  — strictly positive. A negative value
                                would silently pass every "is it too
                                LARGE" check downstream.
    """

    symbol: str = Field(..., min_length=3, pattern=r"^[A-Z0-9][A-Z0-9-]*$")
    direction: RiskDirection
    strategy_id: str
    strategy_version: str = "1.0.0"
    quantity: Decimal = Field(..., gt=0)
    notional_value: Decimal = Field(..., gt=0)
    environment: Literal["live", "paper", "backtest", "shadow"]
    trace_id: str
    # Portfolio-extension fields (optional for backward compat)
    trade_group_id: str | None = None
    position_type: str = "directional"
    # Phase 4 of order-management architecture. Per-intent leverage requested
    # by strategy-decision-agent. None = use exchange default (the legacy
    # behavior, pre-Phase-4).
    leverage: float | None = Field(default=None, ge=0.1, le=125.0)
    # V1 of multi-venue execution (2026-08-08). Canonical venue id from
    # ``platform_models.venue``; None = unspecified. Carried so the risk
    # engine sees which book an intent lands on — it does not gate on this
    # yet (per-venue exposure limits are V2), but a decision made without
    # knowing the venue cannot be revisited after the fact.
    venue: str | None = None


class RiskResponse(BaseModel):
    """Risk engine verdict returned synchronously to the sizing agent."""

    verdict: RiskVerdict
    modifications: list[str] = Field(default_factory=list)
    checks_passed: list[RiskCheckResult] = Field(default_factory=list)
    checks_failed: list[RiskCheckResult] = Field(default_factory=list)
    utilization: dict[str, Any] = Field(default_factory=dict)


class PortfolioRiskCheck(BaseModel):
    """Definition of a portfolio-level risk check (Tier 1 or Tier 2)."""

    check_name: str
    description: str
    tier: Literal[1, 2]
    enabled: bool = True
    threshold: dict[str, Any] = Field(default_factory=dict)
