"""Strict, fail-closed contract for AI-proposed laddered bot trade plans.

Shared language between llm-research-svc (which *proposes* plans via one
structured LLM call) and chart-bot-svc (which *stores and executes* an
operator-activated plan deterministically). ``BotTradePlan`` deliberately
CAN express a trade instruction — that is the point of the chart-bot
feature — so the posture inverts relative to the advisory analysis
contracts: instead of clamping bad price calls out of a read, a plan
failing ANY structural check is rejected outright (``validate_plan``
returns the violations; the producer falls back to a deterministic plan or
errors). ``extra="forbid"`` + enum-typed fields keep the LLM output shape
honest; the validator keeps the economics honest.

v1 scope: long-only (the JSON schema the LLM sees only offers "long"), and
the ``AdaptationEnvelope`` is preset-derived operator policy — never part of
the LLM schema.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "BOT_PLAN_DISCLAIMER",
    "MAX_PLAN_DEVIATION",
    "AdaptationEnvelope",
    "AdaptationMode",
    "BotTemplate",
    "BotTradePlan",
    "EntryStyle",
    "EntryTranche",
    "ExitStyle",
    "ExitTranche",
    "PlanHorizon",
    "PlanViolation",
    "StopKind",
    "StopPlan",
    "TEMPLATE_ENTRY_STYLE",
    "TEMPLATE_EXIT_STYLE",
    "TradeSide",
    "bot_trade_plan_json_schema",
    "entry_is_breakout",
    "freeform_plan_json_schema",
    "net_reward_risk",
    "plan_enters_breakout",
    "uses_trailing_exit",
    "validate_plan",
    "weighted_entry_price",
    "weighted_exit_price",
]

#: Plan prices farther than this fraction from the last close are rejected.
#: Same bar as the market-analysis clamp (MAX_LEVEL_DEVIATION there) — but
#: fatal here rather than silently dropped.
MAX_PLAN_DEVIATION = 0.5


class PlanHorizon(StrEnum):
    """Time horizon the plan's thesis applies to (mirrors AnalysisHorizon)."""

    INTRADAY = "intraday"
    DAYS = "days"
    WEEKS = "weeks"


BOT_PLAN_DISCLAIMER = (
    "AI-proposed plan for an operator-activated PAPER trading bot. Not financial advice. "
    "Nothing executes without operator activation, and every order passes the risk engine."
)

#: Tolerance when checking that tranche weights sum to 1.0.
WEIGHT_SUM_TOLERANCE = 0.01
#: The top entry tranche may reach at most this fraction above the last close
#: (a ladder often starts right at spot; it must not start meaningfully above it).
ENTRY_ABOVE_SPOT_TOLERANCE = 0.005
#: Trailing stop ATR-multiple bounds (mirrors the exit-method framework's sane range).
TRAIL_ATR_BOUNDS = (0.5, 5.0)


class TradeSide(StrEnum):
    """Direction of the bot's position. v1 exposes only LONG to the LLM."""

    LONG = "long"
    SHORT = "short"


class BotTemplate(StrEnum):
    """Strategy template a plan is generated for (locked for the bot's lifetime)."""

    ZONE_ACCUMULATE = "zone_accumulate"
    DCA_ACCUMULATE = "dca_accumulate"
    HOLD = "hold"
    BREAKOUT_FOLLOW = "breakout_follow"  # trend_ride
    #: Free-form: the AI DESIGNS the structure (declares entry direction + exit
    #: mix, including a hybrid partial-TP-then-trailing runner) rather than
    #: filling a fixed template. Still passes the same fail-closed validator.
    FREEFORM = "freeform"


class ExitStyle(StrEnum):
    """How a template exits: a fixed take-profit ladder, or a trailing stop only."""

    TP_LADDER = "tp_ladder"
    TRAILING_ONLY = "trailing_only"


#: Per-template exit style. Trailing-only templates (hold, dca_accumulate) carry
#: no fixed take-profits — they ride with a ratcheting trailing stop, so the
#: validator lets their exit_ladder be empty and requires a trailing stop.
TEMPLATE_EXIT_STYLE: dict[BotTemplate, ExitStyle] = {
    BotTemplate.ZONE_ACCUMULATE: ExitStyle.TP_LADDER,
    BotTemplate.DCA_ACCUMULATE: ExitStyle.TRAILING_ONLY,
    BotTemplate.HOLD: ExitStyle.TRAILING_ONLY,
    BotTemplate.BREAKOUT_FOLLOW: ExitStyle.TRAILING_ONLY,
}


def uses_trailing_exit(template: BotTemplate) -> bool:
    return TEMPLATE_EXIT_STYLE.get(template, ExitStyle.TP_LADDER) is ExitStyle.TRAILING_ONLY


class EntryStyle(StrEnum):
    """How a template enters: buy-limit into dips BELOW spot, or buy-stop on a
    breakout ABOVE spot."""

    LIMIT_BELOW = "limit_below"
    STOP_ABOVE = "stop_above"


#: Per-template entry style. Only breakout_follow (trend_ride) enters ABOVE spot
#: on an upward break; everything else accumulates on dips below spot.
TEMPLATE_ENTRY_STYLE: dict[BotTemplate, EntryStyle] = {
    BotTemplate.ZONE_ACCUMULATE: EntryStyle.LIMIT_BELOW,
    BotTemplate.DCA_ACCUMULATE: EntryStyle.LIMIT_BELOW,
    BotTemplate.HOLD: EntryStyle.LIMIT_BELOW,
    BotTemplate.BREAKOUT_FOLLOW: EntryStyle.STOP_ABOVE,
}


def entry_is_breakout(template: BotTemplate) -> bool:
    return TEMPLATE_ENTRY_STYLE.get(template, EntryStyle.LIMIT_BELOW) is EntryStyle.STOP_ABOVE


def plan_enters_breakout(plan: BotTradePlan, template: BotTemplate) -> bool:
    """Effective entry direction: the named template's fixed direction, or —
    for free-form (and backward-compatibly for any plan) — the plan's own
    declared ``entry_style``. This is the single source of truth the engine
    and validator both use so a free-form plan fills the way it was validated.
    """
    return entry_is_breakout(template) or plan.entry_style is EntryStyle.STOP_ABOVE


class StopKind(StrEnum):
    """How the hard stop behaves once tranches fill."""

    FIXED = "fixed"
    TRAILING = "trailing"


class EntryTranche(BaseModel):
    """One laddered entry: a price band the executor works a limit order into."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    price_low: float = Field(gt=0.0)
    price_high: float = Field(gt=0.0)
    weight: float = Field(gt=0.0, le=1.0, description="Fraction of the bot's capital cap for this tranche.")
    rationale: str = Field(min_length=1)

    @property
    def midpoint(self) -> float:
        return (self.price_low + self.price_high) / 2.0


class ExitTranche(BaseModel):
    """One laddered take-profit: closes ``weight`` of the position at ``price``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    price: float = Field(gt=0.0)
    weight: float = Field(gt=0.0, le=1.0, description="Fraction of the position closed at this target.")
    rationale: str = Field(min_length=1)


class StopPlan(BaseModel):
    """Hard protective stop for the whole position."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    price: float = Field(gt=0.0)
    kind: StopKind
    trail_atr_mult: float | None = Field(
        default=None, description="ATR multiple for kind='trailing'; None for kind='fixed'."
    )
    rationale: str = Field(min_length=1)


class AdaptationEnvelope(BaseModel):
    """Operator-approved bounds for runtime adaptation (§4.7 of the plan doc).

    Preset-derived — NEVER produced by the LLM. chart-bot-svc enforces it:
    in-envelope revisions auto-apply to unfilled tranches; anything outside
    (direction flip, capital increase, structural change) pauses the bot and
    notifies the operator.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_tranche_shift_atr: float = Field(gt=0.0, description="Unfilled entries may re-anchor within ± this × ATR.")
    max_tp_shift_atr: float = Field(gt=0.0, description="Unfilled TPs may shift within ± this × ATR.")
    min_replan_interval_minutes: int = Field(ge=15, description="Cooldown between LLM re-analyses.")
    max_replans_per_day: int = Field(ge=0, description="Hard daily cap on LLM re-analyses.")
    min_material_change_fraction: float = Field(
        gt=0.0, lt=0.1, description="Revisions moving no price by more than this fraction are skipped."
    )


class AdaptationMode(StrEnum):
    """Per-bot governance for how a Tier-2 revision is applied (§4.7 extension).

    * ``AUTONOMOUS`` — an in-bounds revision (including a full re-structure of a
      bot that has NOT yet entered a position) is applied by the deterministic
      gate with no human checkpoint; the operator is notified after the fact.
    * ``APPROVAL`` — in-envelope fine-tuning still auto-applies (it is always a
      re-anchor/tighten within operator-approved bounds), but any out-of-envelope
      structural revision is parked as a pending proposal for the operator to
      approve or reject; the bot keeps running its current plan meanwhile.

    Neither mode lets the LLM execute — it only chooses whether a human
    checkpoint precedes the deterministic apply. A direction flip, and any
    structural change to a bot that already holds a position, escalate in BOTH
    modes (the long-only executor cannot honour a reversal, and a held ladder
    cannot be re-indexed safely). Invariant #1 holds throughout.
    """

    AUTONOMOUS = "autonomous"
    APPROVAL = "approval"


class BotTradePlan(BaseModel):
    """Validated structured output of one bot-plan proposal call."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    side: TradeSide
    thesis: str = Field(min_length=1, description="2-4 sentence case for this plan, citing the provided reads.")
    confidence: float = Field(ge=0.0, le=1.0)
    horizon: PlanHorizon
    #: Where entries sit relative to spot. Named templates set this server-side;
    #: free-form plans declare it. Defaults to LIMIT_BELOW for backward compat
    #: with plans persisted before this field existed.
    entry_style: EntryStyle = EntryStyle.LIMIT_BELOW
    entry_ladder: list[EntryTranche] = Field(min_length=2, max_length=5)
    #: Empty for trailing-only templates (hold, dca_accumulate) — they ride a
    #: trailing stop instead of fixed take-profits.
    exit_ladder: list[ExitTranche] = Field(default_factory=list, max_length=4)
    stop: StopPlan
    #: None = no time-based flatten (hold indefinitely, exit on stop/invalidation).
    time_stop_bars: int | None = Field(
        default=None, ge=1, le=20000, description="Flatten after this many bars without resolution; None to hold."
    )
    invalidation_price: float = Field(gt=0.0, description="Price beyond which the thesis is void (bot auto-pauses).")
    invalidation_reason: str = Field(min_length=1)
    risks: list[str] = Field(default_factory=list)
    disclaimer: str = BOT_PLAN_DISCLAIMER


@dataclass(frozen=True)
class PlanViolation:
    """One failed structural check (machine code + operator-readable message)."""

    code: str
    message: str


def weighted_entry_price(plan: BotTradePlan) -> float:
    """Capital-weighted average entry (tranche midpoints)."""
    total = sum(t.weight for t in plan.entry_ladder)
    return sum(t.midpoint * t.weight for t in plan.entry_ladder) / total


def weighted_exit_price(plan: BotTradePlan) -> float:
    """Position-weighted average take-profit. 0.0 when there is no TP ladder
    (trailing-only templates ride the stop instead of fixed targets)."""
    total = sum(t.weight for t in plan.exit_ladder)
    if total <= 0.0:
        return 0.0
    return sum(t.price * t.weight for t in plan.exit_ladder) / total


def bot_trade_plan_json_schema() -> dict[str, Any]:
    """Strict JSON schema for a NAMED-template proposal call.

    v1 restricts ``side`` to "long", forces at least one risk, and DROPS
    ``entry_style`` — a named template's entry direction is fixed by the
    template and set server-side, so the LLM must not choose it.
    """
    schema = BotTradePlan.model_json_schema()
    schema.pop("title", None)
    _restrict_enum(schema, "side", [TradeSide.LONG.value])
    schema["properties"].pop("entry_style", None)
    required = [r for r in schema.get("required", []) if r != "entry_style"]
    if "risks" not in required:
        required.append("risks")
    schema["required"] = required
    schema["properties"]["risks"]["minItems"] = 1
    return schema


def freeform_plan_json_schema() -> dict[str, Any]:
    """Strict JSON schema for the FREE-FORM proposal call.

    Unlike the named-template schema, the AI DECLARES ``entry_style`` (dip
    below spot vs breakout above spot) and is free to design the exit mix —
    a full take-profit ladder, a pure trailing stop (empty ladder), or a
    HYBRID (partial take-profits whose weights sum to < 1.0, with a trailing
    stop riding the runner). The fail-closed validator enforces coherence.
    """
    schema = BotTradePlan.model_json_schema()
    schema.pop("title", None)
    _restrict_enum(schema, "side", [TradeSide.LONG.value])
    _restrict_enum(schema, "entry_style", [EntryStyle.LIMIT_BELOW.value, EntryStyle.STOP_ABOVE.value])
    required = list(schema.get("required", []))
    for field in ("risks", "entry_style"):
        if field not in required:
            required.append(field)
    schema["required"] = required
    schema["properties"]["risks"]["minItems"] = 1
    return schema


def _restrict_enum(schema: dict[str, Any], field: str, allowed: list[str]) -> None:
    """Narrow an enum-typed field in a pydantic-generated schema (handles $ref/allOf)."""
    prop = schema["properties"][field]
    ref = prop.get("$ref") or next((e.get("$ref") for e in prop.get("allOf", []) if "$ref" in e), None)
    if ref is None:
        prop["enum"] = allowed
        return
    # Inline the narrowed enum instead of mutating the shared $defs entry
    # (other fields may reference the same enum definition).
    schema["properties"][field] = {"type": "string", "enum": allowed, "description": prop.get("description", "")}


def net_reward_risk(
    plan: BotTradePlan,
    *,
    maker_fee_bps: float = 0.0,
    stop_exit_fee_bps: float = 0.0,
) -> float | None:
    """Weighted reward/risk of the ladder, net of estimated fees.

    Win path pays a maker fee getting in AND taking profit; loss path pays a
    maker fee getting in and a taker+slippage fee stopping out. With both rates
    0 this is the gross reward/risk. Returns None when the risk leg is
    non-positive (a degenerate plan other checks already reject).
    """
    avg_entry = weighted_entry_price(plan)
    avg_exit = weighted_exit_price(plan)
    risk = avg_entry - plan.stop.price
    if risk <= 0.0:
        return None
    maker = maker_fee_bps / 10_000.0
    stop_exit = stop_exit_fee_bps / 10_000.0
    reward_net = (avg_exit - avg_entry) - avg_entry * maker - avg_exit * maker
    risk_net = risk + avg_entry * maker + plan.stop.price * stop_exit
    if risk_net <= 0.0:
        return None
    return reward_net / risk_net


def validate_plan(
    plan: BotTradePlan,
    *,
    last_close: float,
    atr: float | None,
    template: BotTemplate,
    min_reward_risk: float,
    min_tranche_spacing_atr: float,
    maker_fee_bps: float = 0.0,
    stop_exit_fee_bps: float = 0.0,
) -> list[PlanViolation]:
    """Fail-closed structural validation. Empty list = plan is acceptable.

    Checks are template-aware where entry geometry differs; v1 implements
    the ``zone_accumulate`` geometry (long ladder below spot). Anything the
    validator cannot prove safe is a violation — plans are rejected, never
    silently repaired.
    """
    violations: list[PlanViolation] = []

    def add(code: str, message: str) -> None:
        violations.append(PlanViolation(code=code, message=message))

    if last_close <= 0.0:
        return [PlanViolation(code="no_reference_price", message="no last close available to validate against")]

    if plan.side is not TradeSide.LONG:
        add("side_not_allowed", "v1 bots are long-only; short plans are rejected")

    if template not in (
        BotTemplate.ZONE_ACCUMULATE,
        BotTemplate.DCA_ACCUMULATE,
        BotTemplate.HOLD,
        BotTemplate.BREAKOUT_FOLLOW,
        BotTemplate.FREEFORM,
    ):
        add("template_not_enabled", f"template {template.value!r} has no validation geometry yet")

    # --- price plausibility (same deviation bar as the analysis clamp, but fatal here)
    all_prices = (
        [t.price_low for t in plan.entry_ladder]
        + [t.price_high for t in plan.entry_ladder]
        + [t.price for t in plan.exit_ladder]
        + [plan.stop.price, plan.invalidation_price]
    )
    for price in all_prices:
        if abs(price - last_close) / last_close > MAX_PLAN_DEVIATION:
            add("price_implausible", f"price {price} deviates more than {MAX_PLAN_DEVIATION:.0%} from {last_close}")
            break

    # --- entry ladder geometry: dip-accumulate enters BELOW spot descending;
    # breakout (trend_ride) enters ABOVE spot ascending. Bands never invert.
    for tranche in plan.entry_ladder:
        if tranche.price_low >= tranche.price_high:
            add("tranche_band_inverted", f"entry tranche band {tranche.price_low}-{tranche.price_high} is inverted")
    breakout = plan_enters_breakout(plan, template)
    if breakout:
        bottom = plan.entry_ladder[0]
        if bottom.price_low < last_close * (1.0 - ENTRY_ABOVE_SPOT_TOLERANCE):
            add("entry_below_spot", f"breakout entry {bottom.price_low} sits below last close {last_close}")
        for prev, cur in zip(plan.entry_ladder, plan.entry_ladder[1:], strict=False):
            if cur.price_low < prev.price_high:
                add(
                    "entries_overlap_or_unsorted",
                    f"breakout entries must ascend without overlap ({cur.price_low} < {prev.price_high})",
                )
                break
    else:
        top = plan.entry_ladder[0]
        if top.price_high > last_close * (1.0 + ENTRY_ABOVE_SPOT_TOLERANCE):
            add("entry_above_spot", f"top entry {top.price_high} sits above last close {last_close}")
        for prev, cur in zip(plan.entry_ladder, plan.entry_ladder[1:], strict=False):
            if cur.price_high > prev.price_low:
                add(
                    "entries_overlap_or_unsorted",
                    f"entry tranches must descend without overlap ({cur.price_high} > {prev.price_low})",
                )
                break
    if atr is not None and atr > 0.0 and len(plan.entry_ladder) >= 2:
        min_gap = min_tranche_spacing_atr * atr
        for prev, cur in zip(plan.entry_ladder, plan.entry_ladder[1:], strict=False):
            if abs(cur.midpoint - prev.midpoint) < min_gap:
                add(
                    "entries_too_close",
                    f"adjacent entry tranches are closer than {min_tranche_spacing_atr}x ATR ({min_gap:.2f})",
                )
                break

    entry_weight = sum(t.weight for t in plan.entry_ladder)
    if abs(entry_weight - 1.0) > WEIGHT_SUM_TOLERANCE:
        add("entry_weights_bad_sum", f"entry weights sum to {entry_weight:.3f}, expected 1.0")
    avg_entry = weighted_entry_price(plan)
    is_freeform = template is BotTemplate.FREEFORM
    exit_style = TEMPLATE_EXIT_STYLE.get(template, ExitStyle.TP_LADDER)
    exit_weight = sum(t.weight for t in plan.exit_ladder)
    has_tps = bool(plan.exit_ladder)
    #: A partial take-profit ladder (weights < 1.0) leaves a RUNNER that rides
    #: the trailing stop — the free-form hybrid exit.
    has_runner = has_tps and exit_weight < 1.0 - WEIGHT_SUM_TOLERANCE

    # --- exit side. Named templates: a full TP ladder (zone_accumulate) or
    # trailing-only (hold, dca). Free-form: the AI's mix — empty (pure trailing),
    # a full ladder, or a HYBRID (partial TPs then a trailing runner).
    if is_freeform:
        if ((not has_tps) or has_runner) and plan.stop.kind is not StopKind.TRAILING:
            add(
                "trailing_stop_required",
                "free-form plan with no fixed take-profits or a trailing runner needs stop.kind 'trailing'",
            )
        if has_tps and exit_weight > 1.0 + WEIGHT_SUM_TOLERANCE:
            add("exit_weights_bad_sum", f"exit weights sum to {exit_weight:.3f}, must be ≤ 1.0")
    else:
        if exit_style is ExitStyle.TRAILING_ONLY:
            if plan.stop.kind is not StopKind.TRAILING:
                add(
                    "trailing_stop_required",
                    f"template {template.value!r} rides a trailing stop; stop.kind must be 'trailing'",
                )
        elif not has_tps:
            add("exit_ladder_required", f"template {template.value!r} needs at least one take-profit")
        if has_tps and abs(exit_weight - 1.0) > WEIGHT_SUM_TOLERANCE:
            add("exit_weights_bad_sum", f"exit weights sum to {exit_weight:.3f}, expected 1.0")

    # Any take-profits present must ascend and clear the weighted entry.
    if has_tps:
        for prev_exit, cur_exit in zip(plan.exit_ladder, plan.exit_ladder[1:], strict=False):
            if cur_exit.price <= prev_exit.price:
                add("exits_not_ascending", "exit ladder prices must strictly ascend")
                break
        if plan.exit_ladder[0].price <= avg_entry:
            add(
                "exit_below_entry",
                f"first take-profit {plan.exit_ladder[0].price} is not above avg entry {avg_entry:.2f}",
            )

    # --- stop below the ladder, invalidation below spot
    lowest_entry = min(t.price_low for t in plan.entry_ladder)
    if plan.stop.price >= lowest_entry:
        add("stop_inside_ladder", f"stop {plan.stop.price} must sit below the lowest entry {lowest_entry}")
    if plan.stop.kind is StopKind.TRAILING:
        lo, hi = TRAIL_ATR_BOUNDS
        if plan.stop.trail_atr_mult is None or not (lo <= plan.stop.trail_atr_mult <= hi):
            add("trail_mult_invalid", f"trailing stop needs trail_atr_mult in [{lo}, {hi}]")
    elif plan.stop.trail_atr_mult is not None:
        add("trail_mult_unexpected", "trail_atr_mult must be None for a fixed stop")
    if plan.invalidation_price >= last_close:
        add("invalidation_above_spot", f"invalidation {plan.invalidation_price} must be below last close for a long")

    # --- reward/risk floor, net of fees. Only a FULL, fixed take-profit ladder
    # has a defined reward target; gross RR flatters a tight plan, so the floor
    # is applied to the NET RR. A trailing-only exit or a hybrid RUNNER captures
    # reward via the trail (unbounded), so the floor does not apply there.
    full_tp_ladder = has_tps and not has_runner and abs(exit_weight - 1.0) <= WEIGHT_SUM_TOLERANCE
    if full_tp_ladder and (is_freeform or exit_style is ExitStyle.TP_LADDER):
        risk = avg_entry - plan.stop.price
        if risk > 0.0:
            rr = net_reward_risk(plan, maker_fee_bps=maker_fee_bps, stop_exit_fee_bps=stop_exit_fee_bps)
            if rr is not None and rr < min_reward_risk:
                fee_note = " (net of fees)" if (maker_fee_bps > 0.0 or stop_exit_fee_bps > 0.0) else ""
                add(
                    "reward_risk_below_floor",
                    f"weighted reward/risk {rr:.2f}{fee_note} is below the floor {min_reward_risk}",
                )

    return violations
