"""Strict, server-validated contracts for narrative opportunity analysis.

Both models deliberately have **no** field that can express a trade instruction
(no entries/exits/sizes/leverage/stops) — a directional *verdict* is a quality
lean, not an order. ``extra="forbid"`` + enum-typed fields make them the
server-side guard the LLM output must pass. The disclaimer is overwritten
server-side after validation, so a mis-behaving model cannot remove it.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from llm_research_svc.news.models import RESEARCH_DISCLAIMER

__all__ = [
    "RESEARCH_DISCLAIMER",
    "FlowAnalysis",
    "FlowPosture",
    "MarketAnalysis",
    "NarrativeAnalysis",
    "NarrativeStage",
    "OpportunityRiskFlag",
    "PortfolioAnalysis",
    "PortfolioVerdict",
    "PortfoliosAnalysis",
    "RadarAnalysis",
    "RankedNarrative",
    "RankedPortfolio",
    "RankedToken",
    "TokenAnalysis",
    "TokenVerdict",
    "flow_json_schema",
    "market_json_schema",
    "narrative_json_schema",
    "portfolio_json_schema",
    "portfolios_json_schema",
    "radar_json_schema",
    "token_json_schema",
]


class TokenVerdict(StrEnum):
    """Advisory quality lean for a token — NOT a trade instruction."""

    CONSTRUCTIVE = "constructive"
    NEUTRAL = "neutral"
    CAUTIOUS = "cautious"
    AVOID = "avoid"


class OpportunityRiskFlag(StrEnum):
    """Caveats the model (or server) attaches to an opportunity assessment."""

    UNLOCK_OVERHANG = "unlock_overhang"
    HIGH_FDV_DILUTION = "high_fdv_dilution"
    THIN_LIQUIDITY = "thin_liquidity"
    INSIDER_HEAVY = "insider_heavy"
    LOW_DEV_ACTIVITY = "low_dev_activity"
    SMART_MONEY_OUTFLOW = "smart_money_outflow"
    LATE_STAGE_NARRATIVE = "late_stage_narrative"
    SPECULATIVE = "speculative"
    DATA_GAPS = "data_gaps"


class NarrativeStage(StrEnum):
    """Advisory lifecycle lean for a narrative/sector — NOT a trade instruction."""

    EMERGING = "emerging"
    ACCELERATING = "accelerating"
    MATURE = "mature"
    FADING = "fading"


class FlowPosture(StrEnum):
    """Advisory macro posture read from capital flows — NOT a trade instruction."""

    RISK_ON = "risk_on"
    BALANCED = "balanced"
    RISK_OFF = "risk_off"
    MIXED = "mixed"


class PortfolioVerdict(StrEnum):
    """Advisory construction lean for a suggested portfolio — NOT a trade instruction."""

    SOUND = "sound"
    BALANCED = "balanced"
    CONCENTRATED = "concentrated"
    AGGRESSIVE = "aggressive"


class TokenAnalysis(BaseModel):
    """Validated structured output of one single-token due-diligence read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    summary: str = Field(min_length=1, description="2-4 sentence read of the token as an opportunity.")
    verdict: TokenVerdict
    confidence: float = Field(ge=0.0, le=1.0)
    metrics_read: str = Field(min_length=1, description="How the provided metrics factor into the verdict.")
    bull_case: list[str] = Field(default_factory=list)
    bear_case: list[str] = Field(default_factory=list)
    risk_flags: list[OpportunityRiskFlag] = Field(default_factory=list)
    disclaimer: str = RESEARCH_DISCLAIMER


class RankedToken(BaseModel):
    """One token's place in the current-set ranking (advisory)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: str = Field(min_length=1)
    verdict: TokenVerdict
    rationale: str = Field(min_length=1)


class MarketAnalysis(BaseModel):
    """Validated structured output of the bulk 'what is most logical now' read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    market_read: str = Field(min_length=1, description="2-4 sentence read of the current opportunity set + regime.")
    ranking: list[RankedToken] = Field(default_factory=list)
    #: Symbol of the single most logical opportunity right now ("" = no clear pick).
    top_pick: str = Field(default="", max_length=32)
    avoid: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    disclaimer: str = RESEARCH_DISCLAIMER


# --- Capital Flows (bulk macro/rotation read) ------------------------------


class FlowAnalysis(BaseModel):
    """Validated structured output of the Capital Flows 'where is capital rotating' read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    regime_read: str = Field(min_length=1, description="2-4 sentence read of the macro regime + rotation.")
    posture: FlowPosture
    rotating_into: list[str] = Field(default_factory=list, description="Narratives/sectors capital is rotating into.")
    rotating_out_of: list[str] = Field(default_factory=list)
    watch_items: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    disclaimer: str = RESEARCH_DISCLAIMER


# --- Narrative Radar (bulk ranking + per-narrative read) -------------------


class RankedNarrative(BaseModel):
    """One narrative's place in the radar ranking (advisory)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    stage: NarrativeStage
    rationale: str = Field(min_length=1)


class RadarAnalysis(BaseModel):
    """Validated structured output of the bulk narrative-rotation read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    radar_read: str = Field(min_length=1, description="2-4 sentence read of the narrative landscape + rotation.")
    ranking: list[RankedNarrative] = Field(default_factory=list)
    emerging: list[str] = Field(default_factory=list, description="Narratives that look early/accelerating.")
    fading: list[str] = Field(default_factory=list, description="Narratives that look late/exhausted.")
    caveats: list[str] = Field(default_factory=list)
    disclaimer: str = RESEARCH_DISCLAIMER


class NarrativeAnalysis(BaseModel):
    """Validated structured output of one single-narrative read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    summary: str = Field(min_length=1, description="2-4 sentence read of the narrative as a theme.")
    stage: NarrativeStage
    confidence: float = Field(ge=0.0, le=1.0)
    metrics_read: str = Field(min_length=1, description="How the provided metrics factor into the stage read.")
    tailwinds: list[str] = Field(default_factory=list)
    headwinds: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    disclaimer: str = RESEARCH_DISCLAIMER


# --- Suggested Portfolios (bulk compare + per-template read) ----------------


class RankedPortfolio(BaseModel):
    """One template's place in the cross-template ranking (advisory)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    template: str = Field(min_length=1)
    verdict: PortfolioVerdict
    rationale: str = Field(min_length=1)


class PortfoliosAnalysis(BaseModel):
    """Validated structured output of the bulk 'which template fits the regime now' read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    portfolios_read: str = Field(min_length=1, description="2-4 sentence read comparing the suggested templates.")
    ranking: list[RankedPortfolio] = Field(default_factory=list)
    #: Template name of the best regime fit right now ("" = no clear pick).
    best_fit: str = Field(default="", max_length=32)
    caveats: list[str] = Field(default_factory=list)
    disclaimer: str = RESEARCH_DISCLAIMER


class PortfolioAnalysis(BaseModel):
    """Validated structured output of one single-template construction read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    summary: str = Field(min_length=1, description="2-4 sentence read of the template's construction.")
    verdict: PortfolioVerdict
    confidence: float = Field(ge=0.0, le=1.0)
    construction_read: str = Field(min_length=1, description="Concentration, risk-tier balance, diversification read.")
    strengths: list[str] = Field(default_factory=list)
    concerns: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    disclaimer: str = RESEARCH_DISCLAIMER


def _require_min_items(schema: dict[str, Any], field: str, minimum: int) -> None:
    """Mark ``field`` required with ``minItems`` (schema-constrained backends obey
    this where prompt instructions alone don't — small local models default to
    the lazy empty list)."""
    if minimum <= 0:
        return
    required = list(schema.get("required", []))
    if field not in required:
        required.append(field)
    schema["required"] = required
    schema["properties"][field]["minItems"] = minimum


def token_json_schema() -> dict[str, Any]:
    """Strict JSON schema for the single-token structured call.

    Forces at least one bull and one bear point so the model reasons both sides
    rather than returning a one-directional take.
    """
    schema = TokenAnalysis.model_json_schema()
    schema.pop("title", None)
    _require_min_items(schema, "bull_case", 1)
    _require_min_items(schema, "bear_case", 1)
    return schema


def market_json_schema(*, min_ranked: int = 0) -> dict[str, Any]:
    """Strict JSON schema for the bulk structured call.

    ``min_ranked`` > 0 forces that many ``ranking`` entries so the model actually
    ranks the set instead of returning an empty list.
    """
    schema = MarketAnalysis.model_json_schema()
    schema.pop("title", None)
    _require_min_items(schema, "ranking", min_ranked)
    return schema


def flow_json_schema() -> dict[str, Any]:
    """Strict JSON schema for the Capital Flows structured call."""
    schema = FlowAnalysis.model_json_schema()
    schema.pop("title", None)
    return schema


def radar_json_schema(*, min_ranked: int = 0) -> dict[str, Any]:
    """Strict JSON schema for the bulk narrative-radar call.

    ``min_ranked`` > 0 forces that many ``ranking`` entries so the model actually
    ranks the narratives instead of returning an empty list.
    """
    schema = RadarAnalysis.model_json_schema()
    schema.pop("title", None)
    _require_min_items(schema, "ranking", min_ranked)
    return schema


def narrative_json_schema() -> dict[str, Any]:
    """Strict JSON schema for the single-narrative call.

    Forces at least one tailwind and one headwind so the model reasons both sides.
    """
    schema = NarrativeAnalysis.model_json_schema()
    schema.pop("title", None)
    _require_min_items(schema, "tailwinds", 1)
    _require_min_items(schema, "headwinds", 1)
    return schema


def portfolios_json_schema(*, min_ranked: int = 0) -> dict[str, Any]:
    """Strict JSON schema for the bulk portfolios-compare call."""
    schema = PortfoliosAnalysis.model_json_schema()
    schema.pop("title", None)
    _require_min_items(schema, "ranking", min_ranked)
    return schema


def portfolio_json_schema() -> dict[str, Any]:
    """Strict JSON schema for the single-template construction call.

    Forces at least one strength and one concern so the read is balanced.
    """
    schema = PortfolioAnalysis.model_json_schema()
    schema.pop("title", None)
    _require_min_items(schema, "strengths", 1)
    _require_min_items(schema, "concerns", 1)
    return schema
