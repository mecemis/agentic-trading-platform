"""Strict, server-validated contract for the per-pair chart analysis.

The model deliberately has **no** field that can express a trade
instruction (no entries/exits/sizes/leverage/stops) — ``direction`` is a
directional *lean* and zones are *areas of interest*, not orders.
``extra="forbid"`` + enum-typed fields make this the server-side guard
the LLM output must pass; the disclaimer is overwritten server-side
after validation, and price calls that stray too far from the observed
price range are clamped out by :func:`clamp_price_calls`.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from llm_research_svc.news.models import RESEARCH_DISCLAIMER

__all__ = [
    "RESEARCH_DISCLAIMER",
    "AnalysisHorizon",
    "FusedOutlook",
    "MarketDirection",
    "MarketPairAnalysis",
    "PriceLevelCall",
    "ZoneCall",
    "ZoneKindCall",
    "clamp_price_calls",
    "fused_outlook_json_schema",
    "market_pair_json_schema",
]

#: Levels/zones farther than this fraction from the last close are treated as
#: hallucinated and dropped server-side.
MAX_LEVEL_DEVIATION = 0.5


class MarketDirection(StrEnum):
    """Advisory directional lean for a pair — NOT a trade instruction."""

    STRONGLY_BULLISH = "strongly_bullish"
    BULLISH = "bullish"
    NEUTRAL = "neutral"
    BEARISH = "bearish"
    STRONGLY_BEARISH = "strongly_bearish"
    UNCERTAIN = "uncertain"


class AnalysisHorizon(StrEnum):
    """Time horizon the directional lean applies to."""

    INTRADAY = "intraday"
    DAYS = "days"
    WEEKS = "weeks"


class LevelImportance(StrEnum):
    """How load-bearing the model judges a level to be."""

    MAJOR = "major"
    MODERATE = "moderate"
    MINOR = "minor"


class ZoneKindCall(StrEnum):
    """Advisory area-of-interest kind — NOT an order to buy or sell."""

    ACCUMULATION = "accumulation"
    DISTRIBUTION = "distribution"


class PriceLevelCall(BaseModel):
    """One support/resistance level the model considers key."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    price: float = Field(gt=0.0)
    importance: LevelImportance
    rationale: str = Field(min_length=1)


class ZoneCall(BaseModel):
    """One accumulation/distribution area of interest (advisory)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: ZoneKindCall
    low: float = Field(gt=0.0)
    high: float = Field(gt=0.0)
    rationale: str = Field(min_length=1)


class MarketPairAnalysis(BaseModel):
    """Validated structured output of one per-pair chart read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    summary: str = Field(min_length=1, description="2-4 sentence read of the pair's current setup.")
    direction: MarketDirection
    confidence: float = Field(ge=0.0, le=1.0)
    horizon: AnalysisHorizon
    technical_read: str = Field(min_length=1, description="How price structure/levels/indicators drive the lean.")
    news_read: str = Field(default="", description="How recent news factors in ('' when none is relevant).")
    key_supports: list[PriceLevelCall] = Field(default_factory=list)
    key_resistances: list[PriceLevelCall] = Field(default_factory=list)
    zones: list[ZoneCall] = Field(default_factory=list)
    catalysts: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    invalidation: str = Field(min_length=1, description="What price/event development would invalidate this read.")
    disclaimer: str = RESEARCH_DISCLAIMER


class FusedOutlook(BaseModel):
    """Validated structured output of the optional LLM fusion call.

    Combines the technical AI read, the news synthesis and the deterministic
    indicator bias into one final directional lean. Advisory only — same
    no-trade-instruction posture as every other analysis contract.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    direction: MarketDirection
    confidence: float = Field(ge=0.0, le=1.0)
    horizon: AnalysisHorizon
    rationale: str = Field(min_length=1, description="How the components combine into the final lean.")
    agreements: list[str] = Field(default_factory=list, description="Where the components point the same way.")
    conflicts: list[str] = Field(
        default_factory=list, description="Where the components disagree and how it was weighed."
    )
    disclaimer: str = RESEARCH_DISCLAIMER


def _require_min_items(schema: dict[str, Any], field: str, minimum: int) -> None:
    """Mark ``field`` required with ``minItems`` (schema-constrained backends obey
    this where prompt instructions alone don't — small local models default to
    the lazy empty list). Same guard as the news/narrative features."""
    if minimum <= 0:
        return
    required = list(schema.get("required", []))
    if field not in required:
        required.append(field)
    schema["required"] = required
    schema["properties"][field]["minItems"] = minimum


def market_pair_json_schema() -> dict[str, Any]:
    """Strict JSON schema for the per-pair structured call.

    Forces at least one support, one resistance and one risk so the model
    reasons both sides of the chart rather than returning a one-directional
    take with empty level lists.
    """
    schema = MarketPairAnalysis.model_json_schema()
    schema.pop("title", None)
    _require_min_items(schema, "key_supports", 1)
    _require_min_items(schema, "key_resistances", 1)
    _require_min_items(schema, "risks", 1)
    return schema


def fused_outlook_json_schema() -> dict[str, Any]:
    """Strict JSON schema for the fusion structured call."""
    schema = FusedOutlook.model_json_schema()
    schema.pop("title", None)
    return schema


def clamp_price_calls(analysis: MarketPairAnalysis, *, last_close: float) -> MarketPairAnalysis:
    """Drop level/zone calls farther than ``MAX_LEVEL_DEVIATION`` from the last close.

    Schema constraints keep the *shape* honest; this keeps the *prices* honest —
    a hallucinated level at 10x the market must never reach the chart.
    """
    if last_close <= 0.0:
        return analysis

    def plausible(price: float) -> bool:
        return abs(price - last_close) / last_close <= MAX_LEVEL_DEVIATION

    return analysis.model_copy(
        update={
            "key_supports": [level for level in analysis.key_supports if plausible(level.price)],
            "key_resistances": [level for level in analysis.key_resistances if plausible(level.price)],
            "zones": [zone for zone in analysis.zones if plausible(zone.low) and plausible(zone.high)],
        }
    )
