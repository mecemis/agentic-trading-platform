"""Strict, server-validated contract for the value-screen analyses.

Same posture as every other AI surface here: ``extra="forbid"``, enum-typed
verdicts, no field that can express a trade — no entries, exits, sizes, stops or
price targets — and a disclaimer overwritten server-side after validation.

The question this schema is shaped around is **not** "will this go up". The
screen has already established that a company is statistically cheap; the only
thing left worth asking an AI is whether it is cheap *for a reason*. So the
central field is a trap verdict, and the schema makes the trap case as
expressible as the bargain case — a shape that can only say "undervalued" would
launder the ranking back to the operator as insight.

Three rules are enforced here rather than hoped for in a prompt.

**Every read must name what makes it cheap.** A company can screen cheap on
earnings that will not repeat, on a book value that is about to be written down,
or on a price that genuinely lags the business. These are different situations
with the same composite score, and a read that does not distinguish them has
said nothing.

**Every read must carry a falsifier.** ``what_would_break_it`` is required and
non-empty. A thesis without one is a tip.

**The screen's own score may not be the evidence.** The operator can already
sort by it. ``evidence_basis`` has no option for "it ranks highly", so a model
that has nothing else to say must return ``insufficient`` — which is a valid and
frequently correct answer.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from llm_research_svc.news.models import RESEARCH_DISCLAIMER

__all__ = [
    "RESEARCH_DISCLAIMER",
    "CheapnessDriver",
    "Conviction",
    "EvidenceBasis",
    "HorizonRead",
    "TrapRisk",
    "ValueVerdict",
    "ValueRead",
    "value_read_json_schema",
]


class ValueVerdict(StrEnum):
    """What the cheapness most likely IS. Not what to do about it."""

    #: The price lags a business whose economics are intact.
    MISPRICED = "mispriced"
    #: Cheap because something is deteriorating. The default suspicion.
    VALUE_TRAP = "value_trap"
    #: Cheap on one measure, ordinary once the rest is read.
    FAIRLY_PRICED = "fairly_priced"
    #: The supplied data does not support any of the above.
    INSUFFICIENT = "insufficient"


class CheapnessDriver(StrEnum):
    """Which mechanism is producing the low multiple.

    Named explicitly because these carry completely different risks behind the
    same composite score, and the distinction is the substance of the read.
    """

    #: Earnings inflated by something non-recurring.
    ONE_OFF_EARNINGS = "one_off_earnings"
    #: Assets carried above what they would fetch.
    STALE_BOOK_VALUE = "stale_book_value"
    #: A structural decline the market has priced and the accounts have not yet shown.
    DECLINING_BUSINESS = "declining_business"
    #: Leverage doing the work: cheap on equity, expensive on the whole firm.
    LEVERAGE = "leverage"
    #: Sector-wide de-rating rather than anything company-specific.
    SECTOR_DERATING = "sector_derating"
    #: Cyclical trough earnings, which look expensive and often are not.
    CYCLICAL_TROUGH = "cyclical_trough"
    #: A currency, regulatory or governance discount.
    COUNTRY_OR_GOVERNANCE = "country_or_governance"
    #: Nothing identified: the price simply lags.
    PRICE_LAG = "price_lag"


class EvidenceBasis(StrEnum):
    """What a judgement actually rests on.

    There is deliberately no "it ranks highly on the screen" option. The operator
    can sort by the composite already; a model that restates the ranking has
    added nothing, and must say ``insufficient`` instead.
    """

    BALANCE_SHEET = "balance_sheet"
    CASH_FLOW = "cash_flow"
    MARGIN_TREND = "margin_trend"
    EARNINGS_QUALITY = "earnings_quality"
    LEVERAGE_AND_COVER = "leverage_and_cover"
    FX_EXPOSURE = "fx_exposure"
    SECTOR_CONTEXT = "sector_context"
    MARKET_REGIME = "market_regime"


class Conviction(StrEnum):
    STRONG = "strong"
    MODERATE = "moderate"
    WEAK = "weak"
    INSUFFICIENT = "insufficient"


class TrapRisk(BaseModel):
    """One concrete way the cheapness could be justified rather than an error."""

    model_config = ConfigDict(extra="forbid")

    risk: str = Field(description="The mechanism, stated concretely.", max_length=400)
    evidence: EvidenceBasis
    #: What in the supplied figures shows it. A risk with no observation behind
    #: it is speculation wearing the shape of analysis.
    observation: str = Field(description="The figure or trend that shows it.", max_length=400)


class HorizonRead(BaseModel):
    """One horizon's view. Medium and long are kept apart because they disagree."""

    model_config = ConfigDict(extra="forbid")

    verdict: ValueVerdict
    conviction: Conviction
    reasoning: str = Field(max_length=1200)


class ValueRead(BaseModel):
    """One company's answer to "is this cheap for a reason?"."""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(max_length=16)
    market: str = Field(max_length=8)
    #: Why it screens cheap at all. The substance of the read.
    cheapness_driver: CheapnessDriver
    driver_explanation: str = Field(max_length=1000)
    #: Medium term is 3-6 months; long term 12 months and beyond. A single
    #: verdict would silently pick one and hide the disagreement.
    medium_term: HorizonRead
    long_term: HorizonRead
    trap_risks: list[TrapRisk] = Field(default_factory=list, max_length=6)
    #: The case FOR the price being wrong, stated separately so it can be weighed
    #: against the risks rather than blended with them.
    mispricing_case: str = Field(default="", max_length=1200)
    #: Required and non-empty in the emitted schema. A thesis without a falsifier
    #: is a tip.
    what_would_break_it: str = Field(max_length=600)
    evidence_basis: list[EvidenceBasis] = Field(default_factory=list, max_length=8)
    #: Where the market layer changes the reading — a cheap name in a narrow,
    #: falling market is a different proposition from the same name in a broad one.
    regime_note: str = Field(default="", max_length=600)
    caveats: list[str] = Field(default_factory=list, max_length=5)
    disclaimer: str = Field(default=RESEARCH_DISCLAIMER)


def _force_non_empty(schema: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    schema.pop("title", None)
    for field in fields:
        target = schema.get("properties", {}).get(field)
        if isinstance(target, dict):
            target["minLength"] = 1
    return schema


def value_read_json_schema() -> dict[str, Any]:
    """Schema for one company's read.

    ``driver_explanation`` and ``what_would_break_it`` cannot come back empty: a
    verdict with no stated mechanism is an opinion, and one with no falsifier is
    a tip.
    """
    return _force_non_empty(ValueRead.model_json_schema(), ("driver_explanation", "what_would_break_it"))
