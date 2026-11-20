"""Plan proposal: one structured LLM call, fail-closed validation, fallback.

Mirrors ``market_analysis.analyzer`` operationally (synchronous, ephemeral,
backend-switchable) but inverts the safety posture: the output IS a trade
instruction, so a proposal that fails ``validate_plan`` is never repaired —
the planner falls back to a deterministic ladder built from the chart's
computed levels, and if that is not constructible either, the request fails.

The prompt reuses the ``market_analysis`` pair context (same candles, same
computed levels the chart shows, same news block) plus whatever cached AI
reads the dashboard passes along (technical / news synthesis / fused
outlook), so the plan is anchored to numbers the operator can see.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from llm_research_svc.bot_plan.models import (
    BOT_PLAN_DISCLAIMER,
    BotTemplate,
    BotTradePlan,
    EntryTranche,
    ExitTranche,
    PlanHorizon,
    PlanViolation,
    StopKind,
    StopPlan,
    TradeSide,
    bot_trade_plan_json_schema,
    entry_is_breakout,
    freeform_plan_json_schema,
    uses_trailing_exit,
    validate_plan,
)
from llm_research_svc.bot_plan.presets import RiskProfilePreset
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language, localize_system, localized_prompt_version
from llm_research_svc.market_analysis.analyzer import build_pair_prompt
from llm_research_svc.market_analysis.context import PairContext
from platform_observability import get_logger

logger = get_logger(__name__)

BackendResolver = Callable[[str | None], Awaitable[tuple[LLMClient, str, str]]]

_PLAN_TOOL = "propose_bot_plan"
_SELECT_TOOL = "select_strategy"

#: One-line "when to use" guide per template, fed to the strategy-selection call.
_TEMPLATE_GUIDE: dict[BotTemplate, str] = {
    BotTemplate.ZONE_ACCUMULATE: (
        "range/pullback with clear support below and resistance above — buy dips in tranches, "
        "take profit into resistance (fixed targets)."
    ),
    BotTemplate.DCA_ACCUMULATE: (
        "constructive dip you want to accumulate and RIDE the recovery — buy weakness in tranches, "
        "no fixed target, exit on a trailing stop."
    ),
    BotTemplate.HOLD: (
        "strong longer-term conviction — accumulate then HOLD, protected only by a ratcheting "
        "trailing stop (no time stop, no fixed target)."
    ),
    BotTemplate.BREAKOUT_FOLLOW: (
        "price is breaking out / trending UP through resistance — buy the breakout above spot and "
        "ride the trend with a trailing stop."
    ),
}

_SELECT_SYSTEM = (
    "You are choosing the single best trading-bot STRATEGY for one crypto pair from a fixed menu, "
    "given the current market read. You do NOT design prices here — only pick the strategy that fits.\n"
    "Rules:\n"
    "- LONG-only bots. Pick the strategy whose market condition best matches the provided reads "
    "(price structure, indicator bias, news, fused outlook).\n"
    "- Trending/breaking up through resistance → the breakout strategy. Ranging with support to buy "
    "and resistance to sell → the accumulate+distribute strategy. Want to build and ride/hold a dip "
    "with no fixed target → the ride/hold strategies.\n"
    "- If the setup is unclear, prefer the most conservative fit and say so in the rationale.\n"
    "- Answer via the tool with the chosen template and a 1-2 sentence rationale."
)

_PLAN_SYSTEM = (
    "You are designing ONE laddered LONG plan for a paper-trading bot on one crypto pair. "
    "Unlike a market commentary, you MUST output concrete prices — but every price must be defensible "
    "from the provided data.\n"
    "Rules you MUST follow:\n"
    "- LONG only. The plan buys weakness in tranches; it manages exits per the TEMPLATE constraints "
    "given below (a fixed take-profit ladder, or a trailing stop with no fixed targets). Never all-in: "
    "spread entry weights across the ladder (no tranche above 0.5).\n"
    "- Entry tranches are price BANDS, non-overlapping, with weights summing to 1.0. WHERE they sit "
    "and their ORDER depend on the template (dip-accumulate: below spot, descending; breakout: above "
    "spot, ascending) — follow the per-template entry constraints given below.\n"
    "- The hard stop sits below the LOWEST entry band. The invalidation price sits below the last "
    "close and marks where the thesis is structurally wrong (the bot stops adding there).\n"
    "- Respect the requested tranche counts, stop kind/distance and (when a take-profit ladder is "
    "required) the reward/risk floor — plans violating them are rejected by a server-side validator, "
    "not fixed.\n"
    "- Write prices as full absolute numbers in the quote currency exactly as they appear in the "
    "data (e.g. 62394.0) — NEVER abbreviated (62.4), never with k/K/M suffixes.\n"
    "- Reason only from the provided data; never invent prices or facts. Weigh the technical read, "
    "the news synthesis and the fused outlook if provided; conflicts lower confidence.\n"
    "- If the setup is genuinely poor, still emit the best defensible plan but say so in the thesis "
    "and set confidence low — the operator decides whether to activate.\n"
    "- Answer via the tool."
)


class PlanProposalError(Exception):
    """No acceptable plan could be produced (LLM rejected AND no deterministic fallback)."""

    def __init__(self, message: str, violations: list[PlanViolation]) -> None:
        super().__init__(message)
        self.violations = violations


class TemplateSelection(BaseModel):
    """Validated output of the strategy-selection call (the 'AI decides' step)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    template: BotTemplate
    rationale: str = Field(min_length=1)


def template_selection_schema(allowed: list[BotTemplate]) -> dict[str, Any]:
    """Strict schema restricting the chosen template to the enabled menu."""
    return {
        "type": "object",
        "properties": {
            "template": {
                "type": "string",
                "enum": [t.value for t in allowed],
                "description": "The chosen strategy template.",
            },
            "rationale": {"type": "string", "minLength": 1, "description": "1-2 sentences on why it fits."},
        },
        "required": ["template", "rationale"],
        "additionalProperties": False,
    }


def _fmt(value: float) -> str:
    # Plain rendering, no thousands separators (same gotcha as market_analysis).
    return f"{value:.6g}"


def _cached_read_block(name: str, read: dict[str, Any] | None) -> str:
    if not read:
        return f"{name}: not available."
    lines = [f"{name}:"]
    for key in ("direction", "confidence", "horizon", "summary", "thesis", "rationale", "invalidation"):
        value = read.get(key)
        if value not in (None, "", []):
            lines.append(f"- {key}: {value}")
    return "\n".join(lines)


def build_plan_prompt(
    context: PairContext,
    *,
    template: BotTemplate,
    preset: RiskProfilePreset,
    technical: dict[str, Any] | None,
    news: dict[str, Any] | None,
    fused: dict[str, Any] | None,
    atr: float | None,
) -> str:
    """Render pair context + cached AI reads + preset constraints into one prompt."""
    entry_lo, entry_hi = preset.entry_tranches
    exit_lo, exit_hi = preset.exit_tranches
    atr_line = f"ATR (1h): {_fmt(atr)}\n" if atr is not None else ""
    if entry_is_breakout(template):
        entry_line = (
            f"- entry tranches: {entry_lo}-{entry_hi} breakout bands strictly ABOVE the last close, "
            "ordered from lowest to highest (ascending), non-overlapping, anchored to the provided "
            f"resistances/pivots; adjacent midpoints at least {preset.min_tranche_spacing_atr}x ATR apart. "
            "The bot BUYS when price breaks UP through each band.\n"
        )
    else:
        entry_line = (
            f"- entry tranches: {entry_lo}-{entry_hi} bands at or below the last close, "
            f"adjacent band midpoints at least {preset.min_tranche_spacing_atr}x ATR apart\n"
        )
    if uses_trailing_exit(template):
        # hold / dca_accumulate: no fixed take-profits; ride a trailing stop.
        style = (
            "BUY-AND-HOLD — accumulate on weakness, then ride with the trailing stop; no fixed targets"
            if template is BotTemplate.HOLD
            else "KEEP ACCUMULATING on dips and ride the recovery with the trailing stop; no fixed targets"
        )
        time_line = (
            "- time stop: none (hold; exit only on the trailing stop or invalidation)\n"
            if template is BotTemplate.HOLD
            else f"- time stop guidance: about {preset.time_stop_bars} bars (1h), as a safety net\n"
        )
        exit_block = (
            f"- style: {style}\n"
            "- take-profit ladder: EMPTY — do not output any take-profit tranches\n"
            f"- stop: a TRAILING stop (kind='trailing', set trail_atr_mult ~{preset.stop_atr_mult}), "
            "sitting below the lowest entry band\n" + time_line
        )
        closing = (
            "Design the plan now: entry bands with weights and rationale, an EMPTY take-profit ladder, "
            "a TRAILING hard stop with trail_atr_mult, the invalidation price and reason, and the main risks."
        )
    else:
        exit_block = (
            f"- take-profit tranches: {exit_lo}-{exit_hi}, prices strictly above the weighted entry, ascending\n"
            f"- hard stop: about {preset.stop_atr_mult}x ATR below the weighted entry, always below the "
            "lowest entry band\n"
            f"- weighted reward/risk must be at least {preset.min_reward_risk} (net of fees)\n"
            f"- time stop guidance: about {preset.time_stop_bars} bars (1h)\n"
        )
        closing = (
            "Design the ladder now: entry bands with weights and rationale, take-profit ladder with "
            "weights and rationale, the hard stop (fixed or trailing), the time stop, the invalidation "
            "price and reason, and the main risks."
        )
    return (
        build_pair_prompt(context)
        + "\n\n"
        + _cached_read_block("CACHED TECHNICAL AI ANALYSIS", technical)
        + "\n\n"
        + _cached_read_block("CACHED NEWS SYNTHESIS", news)
        + "\n\n"
        + _cached_read_block("CACHED FUSED OUTLOOK", fused)
        + "\n\n"
        + f"PLAN CONSTRAINTS (template={template.value}, risk_profile={preset.profile.value}):\n"
        + atr_line
        + entry_line
        + exit_block
        + "\n"
        + closing
    )


def build_deterministic_plan(
    context: PairContext,
    *,
    preset: RiskProfilePreset,
    atr: float | None,
    template: BotTemplate = BotTemplate.ZONE_ACCUMULATE,
    maker_fee_bps: float = 0.0,
    stop_exit_fee_bps: float = 0.0,
) -> BotTradePlan | None:
    """Ladder built purely from the chart's computed levels — no LLM.

    Used as the fallback when the LLM proposal fails validation, and as the
    guarantee that a plan is always constructible when the chart has usable
    supports/resistances. Returns None when levels are missing or too thin.
    """
    levels = context.levels
    if not levels or atr is None or atr <= 0.0:
        return None
    last_close = context.last_close
    supports = sorted(
        {
            float(level["price"])
            for level in levels.get("levels", [])
            if level.get("kind") == "support" and 0.0 < float(level.get("price", 0.0)) < last_close
        },
        reverse=True,
    )
    resistances = sorted(
        {
            float(level["price"])
            for level in levels.get("levels", [])
            if level.get("kind") == "resistance" and float(level.get("price", 0.0)) > last_close
        }
    )
    trailing = uses_trailing_exit(template)
    breakout = entry_is_breakout(template)
    n_entries = preset.entry_tranches[0]
    min_gap = preset.min_tranche_spacing_atr * atr
    band = 0.25 * atr

    if breakout:
        # trend_ride: ascending breakout bands ABOVE spot from computed resistances.
        spaced_up: list[float] = []
        for price in resistances:
            if price <= last_close + band:  # keep the whole band above spot
                continue
            if not spaced_up or price - spaced_up[-1] >= min_gap:
                spaced_up.append(price)
        if len(spaced_up) < n_entries:
            return None
        # First (lowest) break gets the most weight — momentum entry.
        weights = list(reversed(_ladder_weights(n_entries)))
        entry_ladder = [
            EntryTranche(
                price_low=price - band,
                price_high=price + band,
                weight=weight,
                rationale=f"breakout above computed resistance {_fmt(price)}",
            )
            for price, weight in zip(spaced_up[:n_entries], weights, strict=True)
        ]
    else:
        # Thin the support list so adjacent tranches respect the spacing floor.
        spaced: list[float] = []
        for price in supports:
            if not spaced or spaced[-1] - price >= min_gap:
                spaced.append(price)
        if len(spaced) < n_entries:
            return None
        weights = _ladder_weights(n_entries)
        entry_ladder = [
            EntryTranche(
                price_low=price - band,
                price_high=min(price + band, last_close),
                weight=weight,
                rationale=f"computed support at {_fmt(price)}",
            )
            for price, weight in zip(spaced[:n_entries], weights, strict=True)
        ]

    exit_ladder: list[ExitTranche] = []
    if not trailing:
        # zone_accumulate: a fixed take-profit ladder from computed resistances.
        n_exits = min(preset.exit_tranches[1], max(preset.exit_tranches[0], len(resistances)))
        if len(resistances) < preset.exit_tranches[0]:
            return None
        exit_weights = _ladder_weights(n_exits)
        exit_ladder = [
            ExitTranche(price=price, weight=weight, rationale=f"computed resistance at {_fmt(price)}")
            for price, weight in zip(resistances[:n_exits], exit_weights, strict=True)
        ]

    lowest = min(t.price_low for t in entry_ladder)
    stop_price = lowest - preset.stop_atr_mult * atr
    if stop_price <= 0.0:
        return None

    if trailing:
        stop = StopPlan(
            price=stop_price,
            kind=StopKind.TRAILING,
            trail_atr_mult=min(5.0, max(0.5, preset.stop_atr_mult)),
            rationale=f"trailing {preset.stop_atr_mult}x ATR below the lowest entry band",
        )
        thesis = (
            "Deterministic accumulation from the chart's computed supports; ride the recovery "
            "with a trailing stop (no fixed targets)."
        )
        time_stop = None if template is BotTemplate.HOLD else preset.time_stop_bars
    else:
        stop = StopPlan(
            price=stop_price,
            kind=StopKind.FIXED,
            trail_atr_mult=None,
            rationale=f"{preset.stop_atr_mult}x ATR below the lowest entry band",
        )
        thesis = (
            "Deterministic ladder from the chart's computed levels: accumulate into the "
            "strongest supports below spot, distribute into the computed resistances."
        )
        time_stop = preset.time_stop_bars

    plan = BotTradePlan(
        side=TradeSide.LONG,
        thesis=thesis,
        confidence=0.3,
        horizon=PlanHorizon.DAYS,
        entry_ladder=entry_ladder,
        exit_ladder=exit_ladder,
        stop=stop,
        time_stop_bars=time_stop,
        # Invalidation must sit below spot. For a dip ladder that IS the stop;
        # for a breakout the stop can be above spot (tight, below the break), so
        # clamp the invalidation to just under the last close (break failed).
        invalidation_price=min(stop_price, last_close * 0.99),
        invalidation_reason=(
            "price falling back below the breakout invalidates the trend"
            if breakout
            else "price losing the lowest computed support invalidates the accumulation case"
        ),
        risks=["deterministic fallback plan — no AI read supports this ladder"],
        disclaimer=BOT_PLAN_DISCLAIMER,
    )
    violations = validate_plan(
        plan,
        last_close=last_close,
        atr=atr,
        template=template,
        min_reward_risk=preset.min_reward_risk,
        min_tranche_spacing_atr=preset.min_tranche_spacing_atr,
        maker_fee_bps=maker_fee_bps,
        stop_exit_fee_bps=stop_exit_fee_bps,
    )
    return plan if not violations else None


def _ladder_weights(count: int) -> list[float]:
    """Deeper tranches get slightly more weight; sums to 1.0 exactly."""
    raw = [1.0 + 0.25 * i for i in range(count)]
    total = sum(raw)
    weights = [round(w / total, 4) for w in raw]
    weights[-1] = round(weights[-1] + (1.0 - sum(weights)), 4)
    return weights


def build_freeform_prompt(
    context: PairContext,
    *,
    preset: RiskProfilePreset,
    technical: dict[str, Any] | None,
    news: dict[str, Any] | None,
    fused: dict[str, Any] | None,
    atr: float | None,
) -> str:
    """Free-form: hand the AI the full toolbox and let it DESIGN the structure."""
    atr_line = f"ATR (1h): {_fmt(atr)}\n" if atr is not None else ""
    return (
        build_pair_prompt(context)
        + "\n\n"
        + _cached_read_block("CACHED TECHNICAL AI ANALYSIS", technical)
        + "\n\n"
        + _cached_read_block("CACHED NEWS SYNTHESIS", news)
        + "\n\n"
        + _cached_read_block("CACHED FUSED OUTLOOK", fused)
        + "\n\n"
        + "FREE-FORM DESIGN — you choose the whole structure:\n"
        + atr_line
        + "- entry_style: 'limit_below' (buy dips: 2-5 bands BELOW spot, descending) OR 'stop_above' "
        + "(buy a breakout: 2-5 bands ABOVE spot, ascending). Declare it. Non-overlapping, weights sum to 1.0, "
        + f"adjacent midpoints at least {preset.min_tranche_spacing_atr}x ATR apart.\n"
        + "- exit: pick the mix that fits — a FULL take-profit ladder (weights sum to 1.0, fixed or trailing "
        + "stop), a PURE trailing stop (empty take-profit ladder, no fixed target), or a HYBRID: take partial "
        + "profits (take-profit weights sum to LESS than 1.0) and let the remainder run on a trailing stop.\n"
        + "- if you leave any position to run (empty or partial take-profits), the stop MUST be trailing "
        + f"(kind='trailing', trail_atr_mult ~{preset.stop_atr_mult}).\n"
        + "- the hard stop sits below the LOWEST entry band; the invalidation price sits below spot.\n"
        + "- a full take-profit ladder must clear a reward/risk of at least "
        + f"{preset.min_reward_risk} (net of fees); take-profits ascend and sit above the weighted entry.\n\n"
        + "Design the plan now: declare entry_style, the entry bands, the exit mix (take-profit ladder and/or "
        + "trailing runner), the stop, the time stop (or none), the invalidation, and the risks."
    )


def build_select_prompt(
    context: PairContext,
    *,
    allowed: list[BotTemplate],
    technical: dict[str, Any] | None,
    news: dict[str, Any] | None,
    fused: dict[str, Any] | None,
) -> str:
    """Render the pair context + cached reads + the strategy menu for selection."""
    menu = "\n".join(f"- {t.value}: {_TEMPLATE_GUIDE[t]}" for t in allowed)
    return (
        build_pair_prompt(context)
        + "\n\n"
        + _cached_read_block("CACHED TECHNICAL AI ANALYSIS", technical)
        + "\n\n"
        + _cached_read_block("CACHED NEWS SYNTHESIS", news)
        + "\n\n"
        + _cached_read_block("CACHED FUSED OUTLOOK", fused)
        + "\n\n"
        + f"STRATEGY MENU (pick exactly one):\n{menu}\n\n"
        + "Choose the strategy that best fits this market now, and give a 1-2 sentence rationale."
    )


class BotPlanner:
    """Runs one plan proposal per operator request (no persistence here)."""

    def __init__(
        self,
        *,
        resolve_backend: BackendResolver,
        prompt_version: str = "bot-plan-v1",
        max_tokens: int = 2000,
        maker_fee_bps: float = 0.0,
        stop_exit_fee_bps: float = 0.0,
    ) -> None:
        self._resolve_backend = resolve_backend
        self._prompt_version = prompt_version
        self._max_tokens = max_tokens
        self._maker_fee_bps = maker_fee_bps
        self._stop_exit_fee_bps = stop_exit_fee_bps

    async def propose(
        self,
        context: PairContext,
        *,
        template: BotTemplate,
        preset: RiskProfilePreset,
        technical: dict[str, Any] | None = None,
        news: dict[str, Any] | None = None,
        fused: dict[str, Any] | None = None,
        requested_backend: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[BotTradePlan, str, dict[str, str]]:
        """Return ``(plan, source, meta)`` where source is 'llm' or 'deterministic_fallback'.

        Raises PlanProposalError when neither the LLM plan nor the
        deterministic fallback validates.
        """
        atr = _context_atr(context)
        llm, model, backend = await self._resolve_backend(requested_backend)
        meta = {
            "backend": backend,
            "model": model,
            "prompt_version": localized_prompt_version(self._prompt_version, language),
        }
        violations: list[PlanViolation] = []
        plan: BotTradePlan | None = None
        is_freeform = template is BotTemplate.FREEFORM
        if is_freeform:
            prompt = build_freeform_prompt(context, preset=preset, technical=technical, news=news, fused=fused, atr=atr)
            schema = freeform_plan_json_schema()
        else:
            prompt = build_plan_prompt(
                context, template=template, preset=preset, technical=technical, news=news, fused=fused, atr=atr
            )
            schema = bot_trade_plan_json_schema()
        try:
            result = await llm.structured_call(
                system=localize_system(_PLAN_SYSTEM, language),
                user=prompt,
                tool_name=_PLAN_TOOL,
                input_schema=schema,
                model=model,
                max_tokens=self._max_tokens,
            )
            plan = BotTradePlan.model_validate(result.data).model_copy(update={"disclaimer": BOT_PLAN_DISCLAIMER})
            meta["model"] = result.model_id or model
            violations = validate_plan(
                plan,
                last_close=context.last_close,
                atr=atr,
                template=template,
                min_reward_risk=preset.min_reward_risk,
                min_tranche_spacing_atr=preset.min_tranche_spacing_atr,
                maker_fee_bps=self._maker_fee_bps,
                stop_exit_fee_bps=self._stop_exit_fee_bps,
            )
        except PlanProposalError:
            raise
        except Exception as exc:  # noqa: BLE001 — LLM backends fail in arbitrary ways
            logger.warning("bot_plan_llm_call_failed", symbol=context.symbol, error=str(exc), backend=backend)
            violations = [PlanViolation(code="llm_call_failed", message=str(exc))]
            plan = None

        if not violations and plan is not None:
            logger.info(
                "bot_plan_proposed",
                symbol=context.symbol,
                template=template.value,
                risk_profile=preset.profile.value,
                source="llm",
                confidence=plan.confidence,
                entries=len(plan.entry_ladder),
                exits=len(plan.exit_ladder),
                backend=backend,
            )
            return plan, "llm", meta

        logger.warning(
            "bot_plan_rejected",
            symbol=context.symbol,
            template=template.value,
            risk_profile=preset.profile.value,
            violations=[v.code for v in violations],
            backend=backend,
        )
        fallback = build_deterministic_plan(
            context,
            preset=preset,
            atr=atr,
            template=template,
            maker_fee_bps=self._maker_fee_bps,
            stop_exit_fee_bps=self._stop_exit_fee_bps,
        )
        if fallback is None:
            raise PlanProposalError(
                f"no acceptable plan for {context.symbol}: LLM plan rejected "
                f"({', '.join(v.code for v in violations)}) and no deterministic fallback is constructible",
                violations,
            )
        logger.info(
            "bot_plan_proposed",
            symbol=context.symbol,
            template=template.value,
            risk_profile=preset.profile.value,
            source="deterministic_fallback",
            entries=len(fallback.entry_ladder),
            exits=len(fallback.exit_ladder),
            backend=backend,
        )
        return fallback, "deterministic_fallback", meta

    async def select_template(
        self,
        context: PairContext,
        *,
        allowed: list[BotTemplate],
        technical: dict[str, Any] | None = None,
        news: dict[str, Any] | None = None,
        fused: dict[str, Any] | None = None,
        requested_backend: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[BotTemplate, str]:
        """One small structured call: pick the best-fit strategy for this market."""
        llm, model, backend = await self._resolve_backend(requested_backend)
        result = await llm.structured_call(
            system=localize_system(_SELECT_SYSTEM, language),
            user=build_select_prompt(context, allowed=allowed, technical=technical, news=news, fused=fused),
            tool_name=_SELECT_TOOL,
            input_schema=template_selection_schema(allowed),
            model=model,
            max_tokens=400,
        )
        selection = TemplateSelection.model_validate(result.data)
        logger.info(
            "bot_plan_template_selected",
            symbol=context.symbol,
            template=selection.template.value,
            backend=backend,
        )
        return selection.template, selection.rationale

    async def auto_propose(
        self,
        context: PairContext,
        *,
        preset: RiskProfilePreset,
        allowed: list[BotTemplate],
        technical: dict[str, Any] | None = None,
        news: dict[str, Any] | None = None,
        fused: dict[str, Any] | None = None,
        requested_backend: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[BotTradePlan, BotTemplate, str, str, dict[str, str]]:
        """AI-decides: pick the template, then propose a plan for it.

        Returns ``(plan, chosen_template, selection_rationale, source, meta)``.
        Two LLM calls (small selection + full proposal); the proposal keeps its
        own fail-closed validation and deterministic fallback per the chosen
        template.
        """
        template, rationale = await self.select_template(
            context,
            allowed=allowed,
            technical=technical,
            news=news,
            fused=fused,
            requested_backend=requested_backend,
            language=language,
        )
        plan, source, meta = await self.propose(
            context,
            template=template,
            preset=preset,
            technical=technical,
            news=news,
            fused=fused,
            requested_backend=requested_backend,
            language=language,
        )
        return plan, template, rationale, source, meta


def _context_atr(context: PairContext) -> float | None:
    """The 1h ATR14 from the pair context (the ladder-geometry yardstick)."""
    for tf in context.timeframes:
        if tf.interval == "1h":
            return tf.atr14
    return None
