"""API schemas for strategy registry."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

VALID_FAMILIES = frozenset(
    {
        "momentum",
        "mean_reversion",
        "breakout",
        "trend_following",
        "statistical_arbitrage",
        # Single-symbol strategies registered via seed.py historically;
        # add to the API-level allowlist so operator-driven registration
        # can also create them.
        "tsmom",
        "funding_arb",
        "pairs_trading",
        # Carver Systematic Trading (2015) Ch. 7 — vol-scaled EWMAC
        # forecast trend-following. Added 2026-05-08 with PR #119
        # registering the live evaluator.
        "carver_ewmac",
        # Liu/Tsyvinski/Wu (2019/2022) cross-sectional momentum: rank
        # universe by past return, long top decile, short bottom.
        # Added 2026-05-08.
        "cmom",
        # Easley/O'Hara/Yang/Zhang (2024) microstructure-flavored
        # mean-reversion: fade significant moves on wide-spread bars.
        # Added 2026-05-08.
        "microstructure_mr",
        # Cartea/Jaimungal/Penalva (2015) Ch. 12 order-imbalance signal.
        # Trades on threshold crosses of (bid_vol - ask_vol)/(bid_vol +
        # ask_vol) computed from L2 order-book snapshots. Phase 4 dynamic-
        # bucket scalping candidate; needs L2 LOB ingestion. Added 2026-05-15.
        "order_imbalance",
        # Phase 3 / Phase 4 families implemented in backtest_engine_svc but
        # not previously exposed for runtime registration. Most are dormant
        # (killed at H2/H3/H4); volume_spike_continuation passed multi-
        # symbol revalidation 2026-05-15. Added 2026-05-15.
        "volume_spike_continuation",
        "vol_expansion_breakout",
        "liquidation_cascade",
        "perp_spot_basis",
    }
)


# The regime labels the rule-based classifier can actually emit
# (apps/regime-agent/src/regime_agent/classifier.py REGIME_LABELS). The
# decision agent matches strategies via regime_compatibility.contains(label),
# so any label outside this set makes a strategy silently unreachable — and an
# EMPTY list matches nothing at all. Ten of thirteen live strategies were
# invisible for seven weeks this way (2026-07-02 signal-chain diagnosis).
# Pinned against the classifier by tests/unit/test_regime_vocabulary_pinning.py.
CLASSIFIER_REGIME_VOCABULARY: frozenset[str] = frozenset(
    {"trending_up", "trending_down", "ranging", "breakout", "neutral"}
)


def _validate_regime_labels(labels: list[str] | None) -> list[str] | None:
    """Reject regime_compatibility entries the classifier can never emit."""
    if labels is None:
        return labels
    unknown = [x for x in labels if x not in CLASSIFIER_REGIME_VOCABULARY]
    if unknown:
        msg = (
            f"Unknown regime label(s) {unknown}: the classifier only emits "
            f"{sorted(CLASSIFIER_REGIME_VOCABULARY)}. A label outside this set "
            "(e.g. the vol-regime label 'normal') makes the strategy silently "
            "unreachable by the decision agent."
        )
        raise ValueError(msg)
    return labels


class StrategyCreate(BaseModel):
    """Request body for creating a new strategy."""

    model_config = {"frozen": True}

    strategy_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Human-readable ID like 'momentum-btc-v2'.",
    )
    name: str = Field(..., min_length=1, max_length=256)
    family: str = Field(..., min_length=1, max_length=64)
    version_major: int = Field(default=1, ge=0)
    version_minor: int = Field(default=0, ge=0)
    version_patch: int = Field(default=0, ge=0)
    description: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    parameter_bounds: dict[str, Any] = Field(default_factory=dict)
    symbols: list[str] = Field(default_factory=list, min_length=1)
    intervals: list[str] = Field(default_factory=list)
    regime_compatibility: list[str] = Field(default_factory=list)
    max_allocation_pct: float = Field(default=10.0, gt=0, le=100)
    created_by: str = Field(default="operator", min_length=1, max_length=128)

    @field_validator("family")
    @classmethod
    def validate_family(cls, v: str) -> str:
        """Ensure family is one of the recognised strategy families."""
        if v not in VALID_FAMILIES:
            msg = f"Invalid family '{v}'. Must be one of: {sorted(VALID_FAMILIES)}"
            raise ValueError(msg)
        return v

    @field_validator("regime_compatibility")
    @classmethod
    def validate_regime_compatibility(cls, v: list[str]) -> list[str]:
        """Labels must be ones the classifier can emit (see CLASSIFIER_REGIME_VOCABULARY)."""
        return _validate_regime_labels(v) or []


class StrategyUpdate(BaseModel):
    """Request body for partial strategy update."""

    model_config = {"frozen": True}

    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = None
    parameters: dict[str, Any] | None = None
    parameter_bounds: dict[str, Any] | None = None
    symbols: list[str] | None = None
    intervals: list[str] | None = None
    regime_compatibility: list[str] | None = None
    max_allocation_pct: float | None = Field(default=None, gt=0, le=100)
    is_active: bool | None = None

    @field_validator("regime_compatibility")
    @classmethod
    def validate_regime_compatibility(cls, v: list[str] | None) -> list[str] | None:
        """Labels must be ones the classifier can emit (see CLASSIFIER_REGIME_VOCABULARY)."""
        return _validate_regime_labels(v)


class StrategyResponse(BaseModel):
    """Full strategy response DTO."""

    model_config = {"from_attributes": True, "frozen": True}

    id: uuid.UUID
    strategy_id: str
    name: str
    family: str
    version_major: int
    version_minor: int
    version_patch: int
    description: str | None
    parameters: dict[str, Any]
    parameter_bounds: dict[str, Any]
    symbols: list[str]
    intervals: list[str]
    regime_compatibility: list[str]
    current_stage: str
    is_active: bool
    # Why the strategy is inactive (NULL when active). Controlled vocabulary
    # (migration 0017): mainnet_validation_failed / is_degraded / drawdown /
    # auto_retire_drift / replaced_by_mutant / manual / ... — used by the
    # backtest catalog to render "why killed/retired" for operator selection.
    deactivation_reason: str | None = None
    max_allocation_pct: float
    created_by: str
    created_at: datetime
    updated_at: datetime


class StrategyListResponse(BaseModel):
    """Paginated list of strategies."""

    model_config = {"frozen": True}

    items: list[StrategyResponse]
    total: int
    page: int
    limit: int


class PromoteRequest(BaseModel):
    """Request body for promoting a strategy to a new stage."""

    model_config = {"frozen": True}

    target_stage: str = Field(..., min_length=1, max_length=32)
    promoted_by: str = Field(..., min_length=1, max_length=128)
    notes: str | None = None
    gate_checks: dict[str, Any] = Field(default_factory=dict)
    evaluation_summary: dict[str, Any] = Field(default_factory=dict)


class PromotionResponse(BaseModel):
    """Full promotion record response DTO."""

    model_config = {"from_attributes": True, "frozen": True}

    id: uuid.UUID
    strategy_id: str
    from_stage: str
    to_stage: str
    promoted_by: str
    gate_checks: dict[str, Any]
    evaluation_summary: dict[str, Any]
    notes: str | None
    promoted_at: datetime
