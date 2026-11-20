"""Strict, server-validated contract for the earnings preview.

Same posture as every other AI surface here: ``extra="forbid"``, enum-typed
verdicts, no field that can express a trade — no entries, exits, sizes, stops or
price targets — and a disclaimer overwritten server-side after validation.

The shape follows the question the agenda raises. A consensus number invites
"will they beat it", which is the wrong question and not one this platform can
answer. The answerable question is whether beating would even help, and the
measured history is what settles it: a company that beat three of four quarters
and fell on two of them has an expectation problem, not an execution problem.

Hence two enums that carry most of the meaning. ``expectation_status`` says
whether the bar looks already-priced or genuinely low. ``surprise_sensitivity``
says how much this stock has historically cared at all — a name whose typical
reaction is under two percent is telling you the print is not the event.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from llm_research_svc.news.models import RESEARCH_DISCLAIMER

__all__ = [
    "RESEARCH_DISCLAIMER",
    "Conviction",
    "EarningsPreview",
    "ExpectationStatus",
    "SurpriseSensitivity",
    "earnings_preview_json_schema",
]


class ExpectationStatus(StrEnum):
    """Where the bar sits — about the ESTIMATE, never about the price."""

    ALREADY_PRICED = "already_priced"
    ROOM_TO_BEAT = "room_to_beat"
    LOW_BAR = "low_bar"
    UNCLEAR = "unclear"


class SurpriseSensitivity(StrEnum):
    """How much this stock has historically moved on its own report."""

    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"
    UNKNOWN = "unknown"


class Conviction(StrEnum):
    STRONG = "strong"
    MODERATE = "moderate"
    WEAK = "weak"
    INSUFFICIENT = "insufficient"


class EarningsPreview(BaseModel):
    """What the market appears to expect, and what would actually surprise it."""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(max_length=16)
    expectation_status: ExpectationStatus
    surprise_sensitivity: SurpriseSensitivity
    conviction: Conviction
    expectation_read: str = Field(
        min_length=1,
        max_length=800,
        description=(
            "2-4 sentences on what the supplied consensus, its estimate count and last year's "
            "figure imply the street is expecting. Cite the numbers you were given."
        ),
    )
    #: Deliberately about the ESTIMATE, not the price: "a beat of the usual size
    #: would not be news here" is a reading; "this goes to 120" is advice.
    bar_to_clear: str = Field(
        default="",
        max_length=600,
        description=(
            "What would count as a genuine upside or downside surprise RELATIVE TO THE ESTIMATE, "
            "in words. Never a price target and never a position."
        ),
    )
    reaction_read: str = Field(
        default="",
        max_length=700,
        description=(
            "What the measured reaction history implies. If the company beat repeatedly and the "
            "stock fell anyway, say that the expectation was already in the price."
        ),
    )
    positioning_read: str = Field(
        default="",
        max_length=500,
        description="What the supplied short interest says about who is positioned into it. Empty if nothing was supplied.",
    )
    news_read: str = Field(
        default="",
        max_length=600,
        description="What the supplied headlines add beyond the numbers. Say plainly when they add nothing.",
    )
    watch_for: list[str] = Field(
        default_factory=list,
        max_length=5,
        description="What would change this read, stated so it can be checked afterwards.",
    )
    caveats: list[str] = Field(default_factory=list, max_length=5)
    disclaimer: str = Field(default=RESEARCH_DISCLAIMER)


def earnings_preview_json_schema() -> dict[str, Any]:
    return EarningsPreview.model_json_schema()
