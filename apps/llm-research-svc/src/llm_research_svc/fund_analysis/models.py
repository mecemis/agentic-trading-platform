"""Strict, server-validated contract for the TEFAS fund analyses.

Same posture as every other AI surface here: ``extra="forbid"``, enum-typed
verdicts, no field that can express a trade — no entries, exits, sizes, stops or
price targets — and a disclaimer overwritten server-side after validation.

Two shapes, for the two questions the operator asked:

``FundOutlook`` reads one fund. ``CategoryRotation`` reads where money is moving
between fund categories, over a tactical and a thematic horizon kept separate
because they routinely disagree.

One rule is specific to this lane and is enforced by the schema rather than
hoped for in a prompt. Fund return persistence was measured over five years of
TEFAS data before any of this was built, and there is none: the top-minus-bottom
spread wins 38% of periods, its sign flips between windows, and in equity funds
last quarter's winners went on to underperform. So a model may not offer "it has
performed well" as evidence. Every judgement carries an explicit
``evidence_basis`` naming what it actually rests on, and past performance is not
one of the options.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from llm_research_svc.news.models import RESEARCH_DISCLAIMER

__all__ = [
    "RESEARCH_DISCLAIMER",
    "AllocationProposal",
    "CategoryAllocation",
    "CategoryCall",
    "CategoryRotation",
    "Conviction",
    "EvidenceBasis",
    "Exposure",
    "FundOutlook",
    "FundStanding",
    "HorizonView",
    "FundForecast",
    "ForecastDirection",
    "FundCandidate",
    "allocation_proposal_json_schema",
    "fund_forecast_json_schema",
    "category_rotation_json_schema",
    "fund_outlook_json_schema",
]


class Exposure(StrEnum):
    """What a fund is actually exposed to.

    This is the hinge of the whole horizon read. Asking "will this fund rise" is
    asking about manager skill, which was measured over five years and does not
    persist. Asking "what happens to gold exposure if disinflation continues" is
    a question about an asset class, and that IS answerable — so the model must
    name the exposure first and reason about THAT.
    """

    SHORT_RATES = "short_rates"
    DURATION = "duration"
    EQUITY = "equity"
    GOLD = "gold"
    FX = "fx"
    PARTICIPATION = "participation"
    MIXED = "mixed"


class HorizonView(BaseModel):
    """One fund's outlook over one horizon, reasoned through its exposure."""

    model_config = ConfigDict(extra="forbid")

    stance: FundStanding
    conviction: Conviction
    drivers: list[str] = Field(
        default_factory=list,
        max_length=4,
        description=(
            "What moves this EXPOSURE over this horizon — the rate path, the price level, the "
            "currency, the index. Never the fund's own record."
        ),
    )
    reasoning: str = Field(
        min_length=1,
        max_length=600,
        description=(
            "Why, from the supplied macro path and the fund's exposure. Say plainly when the "
            "horizon is too far out for the supplied data to support a view."
        ),
    )


class FundStanding(StrEnum):
    """Where a fund sits against what its money could otherwise have done.

    Deliberately not buy/hold/sell. The comparison IS the finding in a country
    where deposits paid 40%: a fund can rise all year and still be the worst
    place the money could have been.
    """

    BEATS_CASH = "beats_cash"
    MATCHES_CASH = "matches_cash"
    TRAILS_CASH = "trails_cash"
    #: Ahead of peers but behind cash, or the reverse. Common enough here to
    #: need its own value rather than being rounded to one side.
    MIXED = "mixed"
    INSUFFICIENT = "insufficient"


class Conviction(StrEnum):
    STRONG = "strong"
    MODERATE = "moderate"
    WEAK = "weak"
    INSUFFICIENT = "insufficient"


class EvidenceBasis(StrEnum):
    """What a judgement actually rests on.

    Past return is absent by design. It was measured and it does not persist, so
    a schema that let a model cite it would be inviting the one inference the
    data rules out.
    """

    REAL_RETURN = "real_return"
    COST_STRUCTURE = "cost_structure"
    RISK_PROFILE = "risk_profile"
    FLOWS = "flows"
    PEER_CONSISTENCY = "peer_consistency"
    REGULATORY = "regulatory"
    MACRO = "macro"
    #: The honest answer when the measurements do not support a view.
    NONE = "none"


class FundOutlook(BaseModel):
    """One fund, read against inflation, cash and its own peers."""

    model_config = ConfigDict(extra="forbid")

    fon_kodu: str = Field(max_length=16, description="Fund code exactly as supplied.")
    standing: FundStanding
    conviction: Conviction
    evidence_basis: list[EvidenceBasis] = Field(
        default_factory=list,
        max_length=4,
        description=(
            "What this read rests on. Past return is deliberately not an option: it was measured "
            "over five years and does not persist. Use 'none' when nothing supports a view."
        ),
    )
    #: Named before any horizon view, because every one of them reasons about
    #: this rather than about the fund's record.
    exposure: Exposure
    kisa_vade: HorizonView = Field(description="1-3 months.")
    orta_vade: HorizonView = Field(description="6-12 months.")
    uzun_vade: HorizonView = Field(description="2-3 years.")
    what_happened: str = Field(
        min_length=1,
        max_length=800,
        description=(
            "2-4 sentences on what this fund actually did, stated against inflation, the deposit "
            "rate and its category median rather than in nominal lira alone."
        ),
    )
    cost_of_holding: str = Field(
        default="",
        max_length=500,
        description=(
            "What holding this instead of a deposit account has cost or earned over the window, "
            "in words. Empty when the deposit comparison is unavailable."
        ),
    )
    flow_read: str = Field(
        default="",
        max_length=500,
        description=(
            "What subscriptions and redemptions say, separated from what the price did. Say "
            "plainly when a unit split makes the flow unreadable."
        ),
    )
    risks: list[str] = Field(default_factory=list, max_length=5)
    what_would_change_it: list[str] = Field(
        default_factory=list,
        max_length=4,
        description="Observable events that would change this read. A view with no falsifier is a tip.",
    )
    #: The model is required to name where the measured picture misleads, rather
    #: than quietly ranking against it.
    where_the_numbers_mislead: str = Field(
        default="",
        max_length=500,
        description="Where the supplied measurements are most likely to be misread, and why. Empty if nowhere.",
    )
    caveats: list[str] = Field(default_factory=list, max_length=5)
    disclaimer: str = Field(default=RESEARCH_DISCLAIMER)


class CategoryCall(BaseModel):
    """One fund category's read across both horizons."""

    model_config = ConfigDict(extra="forbid")

    kategori: str = Field(max_length=64, description="Category name exactly as supplied.")
    tactical_stance: FundStanding = Field(description="Where it sits over the next 1-3 months.")
    thematic_stance: FundStanding = Field(
        description="Where it sits over 6-12 months. May differ from the tactical read — say so when it does."
    )
    conviction: Conviction
    evidence_basis: list[EvidenceBasis] = Field(default_factory=list, max_length=4)
    rationale: str = Field(
        min_length=1,
        max_length=700,
        description=(
            "Why, citing the supplied measurements — real return against inflation and the deposit "
            "rate, net flows, dispersion inside the category. Where the horizons disagree, explain "
            "the disagreement rather than averaging it away."
        ),
    )
    risks: list[str] = Field(default_factory=list, max_length=5)


class CategoryRotation(BaseModel):
    """Where money is moving between fund categories, and what explains it."""

    model_config = ConfigDict(extra="forbid")

    market_read: str = Field(
        min_length=1,
        max_length=900,
        description=(
            "2-4 sentences on the picture as a whole: what is being bought, what is being "
            "redeemed, and whether real returns justify it."
        ),
    )
    calls: list[CategoryCall] = Field(default_factory=list, max_length=12)
    gaining: list[str] = Field(default_factory=list, max_length=5, description="Categories taking money in.")
    losing: list[str] = Field(default_factory=list, max_length=5)
    #: Turkish deposit rates are the alternative to every one of these, so the
    #: model must state the comparison rather than leave it implicit.
    versus_cash: str = Field(
        default="",
        max_length=600,
        description="Which categories, if any, are worth the risk over simply holding a deposit account, and why.",
    )
    news_read: str = Field(
        default="",
        max_length=700,
        description=(
            "What the supplied SPK decisions and headlines add beyond the numbers. Say plainly when they add nothing."
        ),
    )
    caveats: list[str] = Field(default_factory=list, max_length=5)
    disclaimer: str = Field(default=RESEARCH_DISCLAIMER)


def _force_non_empty(schema: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    schema.pop("title", None)
    for field_name in fields:
        target = schema.get("properties", {}).get(field_name)
        if isinstance(target, dict):
            target["minLength"] = 1
    return schema


def fund_outlook_json_schema() -> dict[str, Any]:
    """Schema for one fund's read. ``what_happened`` cannot come back empty: a
    standing with no stated reasoning is a verdict with no argument."""
    return _force_non_empty(FundOutlook.model_json_schema(), ("what_happened",))


def category_rotation_json_schema() -> dict[str, Any]:
    return _force_non_empty(CategoryRotation.model_json_schema(), ("market_read",))


class CategoryAllocation(BaseModel):
    """One category's proposed weight, and the case for it."""

    model_config = ConfigDict(extra="forbid")

    kategori: str = Field(max_length=64, description="Category name exactly as supplied.")
    agirlik_pct: float = Field(ge=0.0, le=100.0)
    exposure: Exposure
    rationale: str = Field(
        min_length=1,
        max_length=500,
        description=(
            "Why this exposure deserves this weight over the stated horizon, from the macro path. "
            "Never from any fund's record."
        ),
    )


class AllocationProposal(BaseModel):
    """Category weights proposed for a goal.

    The division of labour is deliberate and is the reason this schema exists.
    The model chooses the ALLOCATION — which asset classes the money is exposed
    to — because that is macro reasoning and it is answerable. It does NOT choose
    the funds: within a category the differentiator is manager skill, which was
    measured over five years and does not persist, so fund selection stays with
    the deterministic builder. There is no field here for a fund code.
    """

    model_config = ConfigDict(extra="forbid")

    goal: str = Field(max_length=48)
    horizon: str = Field(max_length=32, description="The horizon the weights are set for.")
    allocation: list[CategoryAllocation] = Field(default_factory=list, max_length=8)
    market_read: str = Field(
        min_length=1,
        max_length=800,
        description=(
            "2-4 sentences on the macro path and what it implies for the mix: where inflation and "
            "the deposit rate are heading, and what that does to the bar every fund must clear."
        ),
    )
    #: The model is required to say what breaks its own allocation.
    what_would_change_it: list[str] = Field(default_factory=list, max_length=4)
    risks: list[str] = Field(default_factory=list, max_length=5)
    caveats: list[str] = Field(default_factory=list, max_length=5)
    disclaimer: str = Field(default=RESEARCH_DISCLAIMER)


def allocation_proposal_json_schema() -> dict[str, Any]:
    return _force_non_empty(AllocationProposal.model_json_schema(), ("market_read",))


class ForecastDirection(StrEnum):
    """What a forward call on a fund can say.

    Never a price and never a percentage. "Rises" alone is close to meaningless
    in a currency losing a third of its value a year, so the useful call is
    always relative to what the money could otherwise have done.
    """

    BEATS_CASH = "nakdi_yener"
    KEEPS_UP = "enflasyonu_yener"
    LAGS = "geride_kalir"
    UNCERTAIN = "belirsiz"


class FundCandidate(BaseModel):
    """One fund the model expects to do better or worse, and why.

    ``evidence_basis`` reuses the same enum as every other read here, and that
    enum has no value for past return. A ranked list of funds is exactly where a
    model reaches for "it has performed well", so the one place it must not be
    able to is this one.
    """

    model_config = ConfigDict(extra="forbid")

    fon_kodu: str = Field(max_length=16, description="Fund code exactly as supplied.")
    rank: int = Field(ge=1)
    exposure: Exposure
    kisa_vade: ForecastDirection = Field(description="1-3 months.")
    orta_vade: ForecastDirection = Field(description="6-12 months.")
    uzun_vade: ForecastDirection = Field(description="2-3 years.")
    conviction: Conviction
    evidence_basis: list[EvidenceBasis] = Field(default_factory=list, max_length=4)
    case: str = Field(
        min_length=1,
        max_length=600,
        description=(
            "Why this fund rather than another in the same category — flows, a regulatory event, "
            "its exposure against the macro path. If the only thing separating it from its peers "
            "is its record, say so and rank it 'belirsiz' instead."
        ),
    )
    what_would_break_it: list[str] = Field(
        default_factory=list,
        max_length=4,
        description="Observable events that would falsify the call. A call with none is a guess.",
    )


class FundForecast(BaseModel):
    """A ranked forward view across funds.

    Offered because the persistence research measured ONE predictor — ranking on
    past return — and killed it. Flows, exposure, regulatory events and the macro
    path were never tested, and refusing every forward call on the strength of a
    test that covered one of them would claim more than was measured.

    Every call made here is logged and scored later against what actually
    happened, so the surface can eventually state its own hit rate instead of
    asking to be believed.
    """

    model_config = ConfigDict(extra="forbid")

    market_read: str = Field(
        min_length=1,
        max_length=900,
        description=(
            "2-4 sentences on the macro path and where money is moving, and what that implies for "
            "which exposures are favoured."
        ),
    )
    candidates: list[FundCandidate] = Field(default_factory=list, max_length=12)
    avoid: list[str] = Field(
        default_factory=list,
        max_length=6,
        description="Fund codes whose numbers look strong but whose evidence does not support them.",
    )
    #: The model is required to say where its own method is weakest.
    where_this_could_be_wrong: str = Field(
        default="",
        max_length=600,
        description=(
            "The weakest link in this forecast. Fund-level calls have not been shown to work on "
            "this data; say what would make these ones no better than chance."
        ),
    )
    caveats: list[str] = Field(default_factory=list, max_length=5)
    disclaimer: str = Field(default=RESEARCH_DISCLAIMER)


def fund_forecast_json_schema() -> dict[str, Any]:
    return _force_non_empty(FundForecast.model_json_schema(), ("market_read",))
