"""Strict, server-validated contract for the squeeze-radar analysis.

Same posture as ``market_analysis``: the schema still has no field that can
express a POSITION — no size, no leverage, no order type, no instruction to
trade. ``extra="forbid"`` plus enum-typed fields make this the server-side guard
the LLM output has to pass, and the disclaimer is overwritten server-side after
validation.

**It does now carry price levels, and that is a deliberate amendment.** The
operator asked to see a suggested entry, stop and targets on the row beside the
measured ones, so the model is allowed to name three kinds of price and nothing
else. Two guards keep that from becoming a trade instruction: the levels are
oriented and range-checked in the analyzer against the direction and the last
close (an inconsistent set is dropped, not shipped), and the disclaimer plus the
tradability note travel with them. ``market_analysis`` has carried
``PriceLevelCall`` on the same terms since PR #354.

One field here is specific to this feature and load-bearing:
``probability_reading``. The model is shown a calibrated probability, its base
rate and its lift, and is required to state which of those it is leaning on.
Without it the narrative tends to restate the percentage as though it were a
forecast the analyst produced, which is exactly the over-claim the whole
surface is built to prevent.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from llm_research_svc.news.models import RESEARCH_DISCLAIMER

__all__ = [
    "RESEARCH_DISCLAIMER",
    "MoveStatus",
    "SqueezeAnalysis",
    "SqueezeBatchAnalysis",
    "SqueezeConviction",
    "SqueezePressure",
    "SqueezeRankedCandidate",
    "coherent_levels",
    "squeeze_batch_json_schema",
    "squeeze_json_schema",
]


class SqueezePressure(StrEnum):
    """How much forced-closure pressure the evidence supports — NOT a signal."""

    BUILDING = "building"
    ELEVATED = "elevated"
    EXTREME = "extreme"
    FADING = "fading"
    ABSENT = "absent"


class SqueezeConviction(StrEnum):
    """How much the evidence actually supports the read."""

    STRONG = "strong"
    MODERATE = "moderate"
    WEAK = "weak"
    INSUFFICIENT = "insufficient"


class MoveStatus(StrEnum):
    """Where the move already is — same vocabulary as the measured tape.

    Deliberately identical to ``market_data_svc.squeeze.logic.MoveStatus`` so
    the model either confirms the measurement or visibly contradicts it. A
    second vocabulary would let the two disagree without anyone noticing.
    """

    NOT_STARTED = "not_started"
    STARTING = "starting"
    UNDERWAY = "underway"
    FIRED = "fired"
    FADED = "faded"


class SqueezeAnalysis(BaseModel):
    """One advisory read of a symbol's forced-closure pressure."""

    model_config = ConfigDict(extra="forbid")

    pressure: SqueezePressure = Field(description="Assessed forced-closure pressure for the requested direction.")
    conviction: SqueezeConviction = Field(description="How strongly the supplied evidence supports the assessment.")
    move_status: MoveStatus = Field(
        description=(
            "Whether the move has already started, judged from the supplied tape (current price versus "
            "its anchor, and current volume versus its trailing median). Agree with the measured status "
            "or contradict it explicitly — never ignore it."
        )
    )
    move_status_reading: str = Field(
        max_length=400,
        description=(
            "Why that status: cite the excursion so far against the qualifying threshold AND the volume "
            "ratio. A move that is mostly spent, or one that spiked and gave itself back, must be said so."
        ),
    )
    assessed_probability_pct: float = Field(
        ge=0.0,
        le=100.0,
        description=(
            "YOUR judgement, in percent, that a qualifying forced-closure event occurs within 24 hours, "
            "conditioned on how much of the move has already happened. Where a calibrated probability is "
            "supplied it is the anchor and a large departure from it must be justified. Where none is "
            "supplied this is a judgement from the evidence, not a measurement."
        ),
    )
    assessed_probability_basis: str = Field(
        max_length=400,
        description=(
            "What that number leans on: the calibrated probability and its base rate where one exists, "
            "the tape, and which evidence blocks moved it. State plainly if it is judgement rather than "
            "measurement."
        ),
    )
    assessed_move_low_pct: float = Field(
        ge=0.0,
        le=500.0,
        description="Low end of the move you would expect IF the event fires, in percent. Conditional.",
    )
    assessed_move_high_pct: float = Field(
        ge=0.0,
        le=500.0,
        description="High end of the same conditional range. Must be >= the low end.",
    )
    summary: str = Field(
        max_length=900,
        description="Two to four sentences describing the current state in plain language.",
    )
    probability_reading: str = Field(
        max_length=400,
        description=(
            "State explicitly how the supplied probability, its base rate and its lift were used — "
            "including whether the probability was flagged as extrapolated and what that means here."
        ),
    )
    move_size_reading: str = Field(
        max_length=400,
        description=(
            "What the conditional move size means for THIS symbol: the qualifying threshold, the "
            "typical excursion when an event fires and its range, and how that compares with the "
            "move on ordinary bars. State that these are conditional on the event occurring. Do NOT "
            "multiply them by the probability or present any product as an expected return."
        ),
    )
    suggested_entry_price: float = Field(
        default=0.0,
        ge=0.0,
        description=(
            "The price you would want to be positioned from, in the symbol's own quote units. "
            "0 means you have no view worth stating — use it rather than inventing a level."
        ),
    )
    suggested_stop_price: float = Field(
        default=0.0,
        ge=0.0,
        description=(
            "The price at which the read is wrong and the position should be out. Must be BELOW "
            "the entry for a short squeeze and ABOVE it for a long flush. 0 means no view."
        ),
    )
    suggested_target_prices: list[float] = Field(
        default_factory=list,
        max_length=3,
        description=(
            "One to three exit prices, ordered nearest first, on the far side of the entry from "
            "the stop. Empty means no view."
        ),
    )
    levels_reading: str = Field(
        default="",
        max_length=500,
        description=(
            "Why those three prices: which measured level, threshold or conditional move each one "
            "comes from, and what the reward-to-risk implies. Say plainly when a level is your own "
            "judgement rather than a restatement of a supplied number."
        ),
    )
    supporting_evidence: list[str] = Field(
        default_factory=list,
        max_length=6,
        description="Specific observations from the supplied data that support the assessment.",
    )
    contradicting_evidence: list[str] = Field(
        default_factory=list,
        max_length=6,
        description="Observations that argue against it. Leave empty ONLY if genuinely none exist.",
    )
    what_would_confirm: list[str] = Field(
        default_factory=list,
        max_length=4,
        description="Observable developments that would strengthen the read. Not trade triggers.",
    )
    what_would_invalidate: list[str] = Field(
        default_factory=list,
        max_length=4,
        description="Observable developments that would kill the read.",
    )
    data_gaps: list[str] = Field(
        default_factory=list,
        max_length=4,
        description="Evidence blocks that were unavailable and how that limits the read.",
    )
    disclaimer: str = Field(default=RESEARCH_DISCLAIMER, description="Fixed research disclaimer.")

    @model_validator(mode="after")
    def _ordered_move_range(self) -> SqueezeAnalysis:
        """An inverted range is repaired, not rejected.

        Small models swap the two often enough that failing the whole read over
        it would cost the operator a call they paid for, and the fix is
        unambiguous — the pair is a range either way round.
        """
        low, high = self.assessed_move_low_pct, self.assessed_move_high_pct
        if high < low:
            self.assessed_move_low_pct, self.assessed_move_high_pct = high, low
        return self


def squeeze_json_schema() -> dict[str, Any]:
    """JSON schema for the structured tool call.

    ``probability_reading`` is forced non-empty: it is the field where the model
    has to state how it used the probability, its base rate and any
    extrapolation flag. An empty string there would let the narrative present a
    percentage with no context, which is precisely what this feature exists to
    prevent.

    ``move_size_reading`` is forced the same way and for the mirrored reason: a
    magnitude quoted without "conditional on the event occurring" attached reads
    as a price target.
    """
    schema = SqueezeAnalysis.model_json_schema()
    schema.pop("title", None)
    for field in ("probability_reading", "move_size_reading", "move_status_reading", "assessed_probability_basis"):
        reading = schema.get("properties", {}).get(field)
        if isinstance(reading, dict):
            reading["minLength"] = 1
    return schema


class SqueezeRankedCandidate(BaseModel):
    """One symbol's place in a comparative read — NOT a recommendation."""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(max_length=32, description="Symbol, exactly as supplied.")
    rank: int = Field(ge=1, description="1 = strongest evidence in this batch.")
    pressure: SqueezePressure = Field(description="Assessed forced-closure pressure for this symbol.")
    move_status: MoveStatus = Field(
        description="Whether this symbol's move has already started, judged from its supplied tape."
    )
    assessed_probability_pct: float = Field(
        ge=0.0,
        le=100.0,
        description=(
            "YOUR judgement, in percent, that a qualifying event occurs within 24 hours for this symbol, "
            "conditioned on how much of its move is already spent."
        ),
    )
    assessed_move_low_pct: float = Field(
        ge=0.0, le=500.0, description="Low end of the conditional move you would expect if it fires, in percent."
    )
    assessed_move_high_pct: float = Field(ge=0.0, le=500.0, description="High end of the same conditional range.")
    suggested_entry_price: float = Field(
        default=0.0, ge=0.0, description="Price you would want to be positioned from for this symbol. 0 means no view."
    )
    suggested_stop_price: float = Field(
        default=0.0,
        ge=0.0,
        description=(
            "Price at which this read is wrong. Below the entry for a short squeeze, above it for a "
            "long flush. 0 means no view."
        ),
    )
    suggested_target_prices: list[float] = Field(
        default_factory=list,
        max_length=3,
        description="One to three exit prices, nearest first, on the far side of the entry from the stop.",
    )
    rationale: str = Field(
        max_length=400,
        description=(
            "Why this symbol ranks here, citing the specific evidence that separates it — including "
            "whether its move has already started."
        ),
    )


class SqueezeBatchAnalysis(BaseModel):
    """A comparative read across several symbols from the same scan."""

    model_config = ConfigDict(extra="forbid")

    ranking: list[SqueezeRankedCandidate] = Field(
        default_factory=list,
        max_length=12,
        description="The supplied symbols ordered by strength of evidence. Every symbol appears once.",
    )
    strongest_symbol: str = Field(
        max_length=32,
        description="The symbol with the most compelling evidence, or empty if none stand out.",
    )
    why_strongest: str = Field(
        max_length=600,
        description=(
            "What separates it from the rest. Must cite the specific evidence, and must not "
            "restate a probability without its base rate."
        ),
    )
    common_theme: str = Field(
        default="",
        max_length=400,
        description="Any state shared across the batch (e.g. a market-wide funding regime). Empty if none.",
    )
    cautions: list[str] = Field(
        default_factory=list,
        max_length=5,
        description="What would make this whole comparison misleading — extrapolation, thin liquidity, data gaps.",
    )
    disclaimer: str = Field(default=RESEARCH_DISCLAIMER, description="Fixed research disclaimer.")


#: A level set further than this multiple of the last close is not a considered
#: view, it is a decimal-point slip — small models occasionally emit one, and a
#: 10x entry rendered beside a live price destroys the whole column's
#: credibility. Wide enough to admit any real squeeze target (the conditional
#: p75 tops out near 30% on the wildest listings) with room to spare.
MAX_LEVEL_DEVIATION = 0.5


def coherent_levels(
    *,
    entry: float,
    stop: float,
    targets: list[float],
    direction: str,
    last_close: float,
) -> bool:
    """Is this level set internally consistent AND anchored to the real price?

    Checked outside the pydantic model because it needs the two things the model
    is never shown as schema: which direction is under assessment, and what the
    symbol actually trades at. A set that fails is DROPPED by the caller rather
    than failing the whole read — the operator paid for the narrative too, and
    an analysis without levels is still worth showing.
    """
    if entry <= 0.0 or stop <= 0.0 or not targets or last_close <= 0.0:
        return False
    if any(price <= 0.0 for price in targets):
        return False
    # Every level within a sane band of the live price.
    low = last_close * (1.0 - MAX_LEVEL_DEVIATION)
    high = last_close * (1.0 + MAX_LEVEL_DEVIATION)
    if any(not (low <= price <= high) for price in (entry, stop, *targets)):
        return False
    # A short squeeze pays going UP, so the stop is below and the targets above.
    if direction == "short":
        return stop < entry and all(price > entry for price in targets)
    return stop > entry and all(price < entry for price in targets)


def squeeze_batch_json_schema() -> dict[str, Any]:
    """JSON schema for the comparative structured call."""
    schema = SqueezeBatchAnalysis.model_json_schema()
    schema.pop("title", None)
    why = schema.get("properties", {}).get("why_strongest")
    if isinstance(why, dict):
        why["minLength"] = 1
    return schema
