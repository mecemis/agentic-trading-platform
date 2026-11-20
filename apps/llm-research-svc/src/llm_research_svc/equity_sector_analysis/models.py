"""Strict, server-validated contract for the US-equity sector analyses.

Same posture as every other AI surface here: ``extra="forbid"``, enum-typed
verdicts, no field that can express a trade — no entries, exits, sizes, stops or
price targets — and a disclaimer overwritten server-side after validation.

Two shapes, because the operator asked two different questions:

``SectorOutlook`` answers "which sectors will gain importance", and does it over
TWO horizons. A tactical 1-3 month call and a 6-12 month thematic one routinely
disagree — capital rotates into a sector for a quarter while the structural story
belongs to another — and a single verdict would silently pick one and hide the
disagreement.

``SectorCompanies`` answers "inside that sector, which companies carry what
potential". Each name gets its own thesis, the evidence it rests on, and what
would break it, because a ranked list without a falsifier is a tip sheet.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from llm_research_svc.news.models import RESEARCH_DISCLAIMER

__all__ = [
    "RESEARCH_DISCLAIMER",
    "CompanyPotential",
    "Conviction",
    "SectorCall",
    "SectorCompanies",
    "SectorOutlook",
    "SectorStance",
    "sector_companies_json_schema",
    "sector_outlook_json_schema",
]


class SectorStance(StrEnum):
    """Where a sector sits in the rotation, not what to do about it."""

    GAINING = "gaining"
    EARLY = "early"
    CROWDED = "crowded"
    FADING = "fading"
    NEUTRAL = "neutral"


class Conviction(StrEnum):
    STRONG = "strong"
    MODERATE = "moderate"
    WEAK = "weak"
    INSUFFICIENT = "insufficient"


class SectorCall(BaseModel):
    """One sector's read across both horizons."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(max_length=48, description="Sector key exactly as supplied.")
    label: str = Field(max_length=64)
    tactical_stance: SectorStance = Field(
        description="Where it sits over the next 1-3 months, judged against the measured rotation."
    )
    thematic_stance: SectorStance = Field(
        description="Where it sits over 6-12 months. May differ from the tactical read — say so when it does."
    )
    conviction: Conviction
    rationale: str = Field(
        min_length=1,
        max_length=700,
        description=(
            "Why, citing the supplied measurements (relative strength, breadth, acceleration, "
            "dispersion) and any headline that bears on it. Where the two horizons disagree, "
            "explain the disagreement rather than averaging it away."
        ),
    )
    drivers: list[str] = Field(default_factory=list, max_length=5, description="What is actually moving it.")
    risks: list[str] = Field(default_factory=list, max_length=5, description="What would break the read.")


class SectorOutlook(BaseModel):
    """A comparative read across the whole sector board."""

    model_config = ConfigDict(extra="forbid")

    market_read: str = Field(
        min_length=1,
        max_length=900,
        description="2-4 sentences on the rotation as a whole: what is being bought, what is being sold, and whether breadth supports it.",
    )
    calls: list[SectorCall] = Field(default_factory=list, max_length=20)
    gaining: list[str] = Field(
        default_factory=list, max_length=6, description="Sector keys expected to gain importance."
    )
    fading: list[str] = Field(default_factory=list, max_length=6)
    #: The measured board is momentum. Where the model thinks the measurement is
    #: about to be wrong, it has to say so explicitly rather than quietly ranking
    #: against it.
    contrarian_note: str = Field(
        default="",
        max_length=600,
        description="Where the measured rotation is most likely to be misleading, and why. Empty if nowhere.",
    )
    news_read: str = Field(
        default="",
        max_length=700,
        description="What the supplied headlines add beyond the price data. Say plainly when they add nothing.",
    )
    caveats: list[str] = Field(default_factory=list, max_length=5)
    disclaimer: str = Field(default=RESEARCH_DISCLAIMER)


class CompanyPotential(BaseModel):
    """One company's potential inside its sector — a thesis, not an instruction."""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(max_length=16)
    rank: int = Field(ge=1)
    conviction: Conviction
    #: Deliberately a WORD, not a price target: the schema must not be able to
    #: express "this goes to 120", which is the line between research and advice.
    potential: str = Field(
        min_length=1,
        max_length=500,
        description=(
            "What could re-rate this company and over what rough horizon, in words. "
            "Never a price target, never a position."
        ),
    )
    evidence: list[str] = Field(
        default_factory=list,
        max_length=5,
        description="The supplied measurements this rests on, cited specifically.",
    )
    what_would_break_it: list[str] = Field(default_factory=list, max_length=4)


class SectorCompanies(BaseModel):
    """The company-level read inside one sector."""

    model_config = ConfigDict(extra="forbid")

    sector_key: str = Field(max_length=48)
    sector_read: str = Field(
        min_length=1,
        max_length=700,
        description="2-4 sentences: is this sector's move broad or carried by a few names, and where inside it is the leadership?",
    )
    companies: list[CompanyPotential] = Field(default_factory=list, max_length=15)
    avoid: list[str] = Field(
        default_factory=list,
        max_length=6,
        description="Names whose numbers look strong but whose evidence does not support them.",
    )
    caveats: list[str] = Field(default_factory=list, max_length=5)
    disclaimer: str = Field(default=RESEARCH_DISCLAIMER)


def _force_non_empty(schema: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    schema.pop("title", None)
    for field in fields:
        target = schema.get("properties", {}).get(field)
        if isinstance(target, dict):
            target["minLength"] = 1
    return schema


def sector_outlook_json_schema() -> dict[str, Any]:
    """Schema for the board-level call. ``market_read`` cannot come back empty:
    a list of stances with no stated reasoning is a verdict with no argument."""
    return _force_non_empty(SectorOutlook.model_json_schema(), ("market_read",))


def sector_companies_json_schema() -> dict[str, Any]:
    return _force_non_empty(SectorCompanies.model_json_schema(), ("sector_read",))
