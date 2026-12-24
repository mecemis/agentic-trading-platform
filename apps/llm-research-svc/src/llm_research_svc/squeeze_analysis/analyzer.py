"""Synchronous, on-demand analyzer for one symbol's forced-closure pressure.

One operator click → one structured LLM call → one server-validated read.
Ephemeral: no queue, no persistence, a re-click regenerates.

Two prompt decisions carry most of the weight here:

**The calibration numbers go into the prompt.** The model is shown the
probability, its base rate, its lift and whether it was extrapolated — and is
required to say which of them it leaned on. A model handed "38%" with no prior
narrates it as alarming; handed "38% against a base rate of 8.4%, flagged
extrapolated" it can say what that actually means. The whole surface exists to
stop a number being read without its context, and the AI layer is the easiest
place to undo that by accident.

**Numbers are rendered without thousands separators.** A price written "62,394"
has repeatedly come back from the model as 62.394 — the separator reads as a
decimal point to a model trained across locales. Every number in this prompt is
plain (``62394.0``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from platform_llm.base import LLMClient
from platform_llm.language import DEFAULT_LANGUAGE, Language, localize_system, localized_prompt_version

from llm_research_svc.squeeze_analysis.context import SqueezeContext
from llm_research_svc.squeeze_analysis.models import (
    RESEARCH_DISCLAIMER,
    SqueezeAnalysis,
    SqueezeBatchAnalysis,
    coherent_levels,
    squeeze_batch_json_schema,
    squeeze_json_schema,
)
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

#: (client, model, backend_name) for one call. ``requested`` = per-request override.
BackendResolver = Callable[[str | None, str | None], Awaitable[tuple[LLMClient, str, str]]]

_TOOL = "assess_squeeze_pressure"
_BATCH_TOOL = "compare_squeeze_candidates"

_SYSTEM = (
    "You are interpreting a derivatives-positioning scan for a crypto perpetual. The question is "
    "whether a FORCED-CLOSURE event is building — shorts being squeezed into buying back, or longs "
    "being flushed into selling out.\n"
    "Rules you MUST follow:\n"
    "- This is research interpretation. You must NOT give position sizing, leverage, order types "
    "or an instruction to trade. You ARE asked for three prices — an entry, a stop and up to "
    "three targets — and nothing beyond them.\n"
    "- Derive those prices from the supplied levels: the last close, the trigger level, the "
    "invalidation level, the qualifying threshold and the conditional move range are all given. "
    "Never invent a price that is not anchored to one of them.\n"
    "- Orientation is not optional. For a SHORT SQUEEZE the stop is BELOW the entry and every "
    "target ABOVE it; for a LONG FLUSH the stop is ABOVE and the targets BELOW. A set that fails "
    "this is discarded server-side and the operator sees no levels at all.\n"
    "- If the evidence does not support a level set — insufficient conviction, a move already "
    "spent, missing feeds — emit 0 for the prices and an empty target list. That is a valid and "
    "often correct answer, and it is better than a fabricated level.\n"
    "- Say in 'levels_reading' which supplied number each price comes from, and where you departed "
    "from the measured plan and why.\n"
    "- Reason ONLY from the supplied data. Never invent prices, numbers, positioning or news.\n"
    "- A probability is meaningless without its base rate. When you cite the probability you MUST "
    "also state the base rate and the resulting lift, and say so in 'probability_reading'.\n"
    "- If the probability is marked EXTRAPOLATED, the model was applied to inputs outside the range "
    "it was validated on. Say that plainly and lower your conviction accordingly.\n"
    "- If no calibrated probability is supplied, the score is an ORDERING device only. Do not "
    "convert it into a likelihood, a percentage, or an 'X out of 10'.\n"
    "- The expected move size is CONDITIONAL on the event occurring — it answers 'how far if', "
    "never 'how likely'. Read it in 'move_size_reading' against the quiet-bar figure supplied "
    "beside it. You must NEVER multiply it by the probability, and never present any such product "
    "as an expected return, edge, or reason to act.\n"
    "- Crowded positioning ALONE predicts nothing — prior testing on this exact data found no edge "
    "in crowding by itself. It becomes interesting only alongside carry cost, a nearby trigger "
    "level and reachable liquidation fuel. Weight accordingly.\n"
    "- The CURRENT TAPE block is measured, not forecast. Decide in 'move_status' whether the move "
    "has already started, using the travel-so-far against the qualifying threshold AND the volume "
    "ratio, and cite BOTH in 'move_status_reading'. Agree with the measured status or contradict it "
    "explicitly — never ignore it.\n"
    "- 'assessed_probability_pct' is YOUR judged chance of a qualifying event within 24h, "
    "CONDITIONED on the tape: a move already largely spent LOWERS it, because the same event only "
    "happens once. Where a calibrated probability is supplied, it is your anchor and any large "
    "departure from it must be justified in 'assessed_probability_basis'; where none is supplied, "
    "say plainly that your number is judgement, not measurement.\n"
    "- 'assessed_move_low_pct'/'assessed_move_high_pct' are the move you would expect IF the event "
    "fires — conditional, like the measured figures, and stated as remaining travel from here rather "
    "than including what has already happened. Never multiply them by your probability.\n"
    "- Write every number plainly, exactly as given (e.g. 62394.0). NEVER use thousands separators "
    "or k/K/M suffixes.\n"
    "- Missing evidence is missing evidence, not confirmation. Name it in 'data_gaps'.\n"
    "- 'insufficient' conviction and 'absent' pressure are valid, and often correct, answers.\n"
    "- Answer via the tool."
)


_BATCH_SYSTEM = (
    "You are COMPARING several crypto perpetuals from one derivatives-positioning scan to say "
    "where forced-closure pressure is most credible RIGHT NOW.\n"
    "Rules you MUST follow:\n"
    "- This is research interpretation. You must NOT give position sizing, leverage, order types "
    "or an instruction to trade, and ranking a symbol first is NOT a recommendation to trade it. "
    "You ARE asked for an entry, a stop and up to three targets per symbol, anchored to that "
    "symbol's own supplied levels.\n"
    "- Orientation is not optional: SHORT SQUEEZE means stop BELOW entry and targets ABOVE; LONG "
    "FLUSH means the reverse. Emit 0 and an empty target list where you have no view — an "
    "inconsistent set is discarded server-side.\n"
    "- Reason ONLY from the supplied data. Never invent prices, numbers, positioning or news.\n"
    "- Rank by STRENGTH OF EVIDENCE, not by the size of the probability. A high probability "
    "flagged EXTRAPOLATED is weaker evidence than a smaller one inside the validated range, "
    "because the validation does not cover those inputs.\n"
    "- Never cite a probability without its base rate. The 'meaning' line gives you the reading; "
    "use it rather than doing the arithmetic yourself.\n"
    "- Crowded positioning ALONE predicts nothing — prior testing on this exact data found no "
    "edge in crowding by itself. It matters only alongside carry cost, a nearby trigger level "
    "and reachable liquidation fuel. A symbol that is merely crowded ranks BELOW one with "
    "confluence, even if its score is higher.\n"
    "- The 'move if it fires' figures are CONDITIONAL on an event occurring. A larger conditional "
    "move is NOT stronger evidence that one will occur, and must not lift a symbol's rank on its "
    "own. Never multiply it by the probability or present the product as an expected return.\n"
    "- Each candidate carries a MEASURED tape line saying how much of its qualifying move has "
    "already happened. Set 'move_status' from it, and rank a symbol whose move is largely spent "
    "BELOW an equivalent one that has not moved yet — the same event only happens once.\n"
    "- 'assessed_probability_pct' is YOUR judged chance of a qualifying event within 24h for that "
    "symbol, conditioned on its tape; 'assessed_move_low_pct'/'assessed_move_high_pct' are the "
    "REMAINING conditional travel if it fires. Never multiply the two.\n"
    "- Every supplied symbol must appear exactly once in 'ranking'.\n"
    "- If nothing genuinely stands out, say so: leave 'strongest_symbol' empty and explain why "
    "in 'why_strongest'. A flat batch is a real and useful answer.\n"
    "- Write every number plainly (e.g. 62394.0). NEVER use thousands separators or k/K/M.\n"
    "- Name in 'cautions' anything that makes the whole comparison shaky: extrapolated inputs, "
    "thin liquidity, missing evidence blocks.\n"
    "- Answer via the tool."
)


def _fmt(value: Any, *, digits: int = 2) -> str:
    """Plain number, no thousands separators (see the module docstring)."""
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _lift_phrase(lift: Any) -> str:
    """Plain-language reading of a lift, so the model does not have to derive one."""
    try:
        value = float(lift)
    except (TypeError, ValueError):
        return "lift unavailable"
    if value <= 0:
        return "lift unavailable"
    if value >= 1.05:
        return f"{_fmt(value)} times MORE likely than the normal base rate"
    if value <= 0.95:
        return f"{_fmt(1.0 / value)} times LESS likely than the normal base rate"
    return "about as likely as the normal base rate"


def _probability_block(probability: dict[str, Any]) -> str:
    if not probability.get("calibrated"):
        return (
            "CALIBRATED PROBABILITY: none deployed for this direction/horizon.\n"
            "  The score below is an ORDERING device only. Do NOT convert it into a likelihood."
        )
    lines = [f"CALIBRATED PROBABILITY (model {probability.get('model_version')}):"]
    for hours, head in (probability.get("horizons") or {}).items():
        base = head.get("base_rate")
        lift = head.get("lift")
        flag = " [EXTRAPOLATED — inputs outside the validated range]" if head.get("extrapolated") else ""
        lines.append(
            f"  {hours}h: probability={_fmt(head.get('probability'), digits=4)}"
            f" base_rate={_fmt(base, digits=4)}"
            f" lift={_fmt(lift)}x{flag}"
        )
        # Spell the lift out. Smaller models reliably fumble the arithmetic —
        # qwen2.5:7b read "lift=0.15x" as "15 times less likely" — and a wrong
        # multiple in the narrative is worse than no multiple, because it reads
        # as precision.
        lines.append(f"    meaning: {_lift_phrase(lift)}")
    if probability.get("extrapolated"):
        lines.append(f"  NOTE: {probability.get('extrapolation_note', 'extrapolated')}")
    return "\n".join(lines)


def _expected_move_block(expected_move: dict[str, Any], *, direction: str) -> str:
    """Conditional move size, with the one forbidden inference named explicitly.

    The instruction not to multiply by the probability is not decoration. A
    model handed "37% chance" and "typically 16%" one line apart will otherwise
    volunteer "so about 6% expected" — which is a tradability claim this family
    was tested for twice and does not have.
    """
    if not expected_move:
        return "EXPECTED MOVE SIZE: unavailable (ATR could not be computed)."
    way = "UP" if direction == "short" else "DOWN"
    lines = [f"EXPECTED MOVE SIZE — CONDITIONAL ON THE EVENT OCCURRING (move is {way}):"]
    for hours, cell in sorted(expected_move.items(), key=lambda kv: int(kv[0])):
        floor = " [the 5% floor sets this, not volatility]" if cell.get("floor_binds") else ""
        flag = " [EXTRAPOLATED — see note below]" if cell.get("extrapolated") else ""
        lines.append(
            f"  {hours}h: qualifying threshold={_fmt(cell.get('threshold_pct'))}%{floor}"
            f" typical={_fmt(cell.get('typical_pct'))}%"
            f" (usual range {_fmt(cell.get('low_pct'))}% to {_fmt(cell.get('high_pct'))}%){flag}"
        )
        lines.append(
            f"    for contrast, when NO event fires the move is typically {_fmt(cell.get('quiet_pct'))}%"
            f" — measured over {cell.get('sample_size')} events"
        )
        if cell.get("extrapolation_note"):
            lines.append(f"    NOTE: {cell['extrapolation_note']}")
    lines.append(
        "  THESE ARE CONDITIONAL. They say how far price travelled WHEN an event happened, "
        "not how likely one is. Do NOT multiply them by the probability and do NOT present "
        "the product as an expected return or a trade — the profitability question was "
        "asked twice on this exact data and answered negatively both times."
    )
    return "\n".join(lines)


#: Plain-language reading of each measured level's basis, so the model quotes
#: WHY a price is where it is instead of restating the number.
_BASIS_PHRASE = {
    "signal_close": "the last close — measured to beat waiting for a confirmation break by 120-237 bps",
    "trigger_break": "the level a break would cascade through (the trigger-proximity component's own number)",
    "window_extreme": "the extreme against the direction over the tape window — a new one undoes the setup",
    "quiet_floor": "the wider of what an ordinary no-event bar travels here and 1 ATR — the exact stop "
    "distance the profitability study watched get taken out before its target",
    "event_threshold": "the move that DEFINES a qualifying event here",
    "conditional_typical": "the median excursion when an event fired",
    "conditional_high": "the p75 excursion when an event fired",
}


def _plan_block(plan: dict[str, Any], *, direction: str) -> str:
    """The measured level plan, as the anchor the model departs from.

    Given to the model for the same reason the calibrated probability is: a
    model asked for an entry price with only a last close in front of it invents
    a round number. Given four levels with their bases it can agree, tighten, or
    say why none of them is where it would want to be.
    """
    if not plan:
        return "MEASURED LEVEL PLAN: unavailable (no ATR or no conditional move for this symbol)."
    way = "UP" if direction == "short" else "DOWN"
    lines = [f"MEASURED LEVEL PLAN — {plan.get('horizon_hours', 24)}h, the qualifying move is {way}:"]
    for name, level in (("entry", plan.get("entry")), ("stop", plan.get("stop")), ("trigger", plan.get("trigger"))):
        if not level:
            continue
        basis = str(level.get("basis") or "")
        lines.append(
            f"  {name}: {_fmt(level.get('price'), digits=6)}"
            f" ({_fmt(level.get('pct_from_entry'))}% from entry) — {_BASIS_PHRASE.get(basis, basis)}"
        )
    for index, level in enumerate(plan.get("targets") or [], start=1):
        basis = str(level.get("basis") or "")
        lines.append(
            f"  target {index}: {_fmt(level.get('price'), digits=6)}"
            f" (+{_fmt(level.get('pct_from_entry'))}% toward the move) — {_BASIS_PHRASE.get(basis, basis)}"
        )
    lines.append(
        f"  stop distance = {_fmt(plan.get('stop_atr_multiple'))} ATR"
        f"{'; widened to the quiet-bar floor' if plan.get('stop_floor_applied') else ''}"
        f" · reward-to-risk against the typical target = {_fmt(plan.get('risk_reward'))}"
    )
    lines.append(
        "  These are restatements of measured numbers, not a validated strategy: every exit rule "
        "tested on this signal lost net of costs, and a 1-ATR stop was taken out by noise before "
        "its target. Use them as YOUR anchor and say where you depart from them."
    )
    return "\n".join(lines)


_TAPE_STATUS_PHRASE = {
    "not_started": "the qualifying move has NOT started",
    "starting": "the move may be starting",
    "underway": "the move is already UNDERWAY",
    "fired": "the qualifying move has ALREADY HAPPENED and is being held",
    "faded": "a qualifying move happened and then gave itself back",
}


def _tape_block(tape: dict[str, Any], *, direction: str) -> str:
    """What has already happened — the half the scan never used to say.

    Placed immediately after the probability on purpose. "38% against a base
    rate of 8.4%" reads completely differently beside "the move is 90% spent",
    and the model is told to condition on exactly that rather than restate the
    calibrated number as though nothing had moved yet.
    """
    if not tape:
        return "CURRENT TAPE: unavailable."
    way = "UP" if direction == "short" else "DOWN"
    status = str(tape.get("status") or "not_started")
    lines = [
        f"CURRENT TAPE — MEASURED, NOT FORECAST (a qualifying move here is {way}):",
        f"  status: {status} — {_TAPE_STATUS_PHRASE.get(status, status)}",
        f"  travelled so far: {_fmt(tape.get('excursion_pct'))}% from the close"
        f" {tape.get('anchor_bars', 'n/a')} bars ago"
        f" (still held at the last close: {_fmt(tape.get('retained_pct'))}%)",
        f"  qualifying threshold: {_fmt(tape.get('threshold_pct'))}%"
        f" -> {_fmt(tape.get('progress'))} of it is already spent",
        f"  latest volume vs its trailing median: {_fmt(tape.get('volume_ratio'))}x (z={_fmt(tape.get('volume_z'))})",
        "  A move that is mostly spent is a WORSE setup, not a better one: the same event can only "
        "happen once, and most of it has already been paid out. Say so plainly when that is the case.",
    ]
    return "\n".join(lines)


def _components_block(components: tuple[dict[str, Any], ...]) -> str:
    if not components:
        return "EVIDENCE COMPONENTS: none"
    lines = ["EVIDENCE COMPONENTS (signed contribution, then why):"]
    for c in components:
        lines.append(f"  {_fmt(c.get('value'), digits=3)}  {c.get('note')}")
    return "\n".join(lines)


def _fuel_block(fuel: dict[str, Any]) -> str:
    bands = fuel.get("bands_pct") or []
    notionals = fuel.get("notional_usd") or []
    if not bands:
        return "MODELLED LIQUIDATION FUEL: unavailable"
    lines = ["MODELLED LIQUIDATION FUEL (estimated notional force-closed within each move):"]
    for band, notional in zip(bands, notionals, strict=False):
        lines.append(f"  within {_fmt(band, digits=1)}%: {_fmt(notional, digits=0)} USD")
    lines.append(
        "  ASSUMPTION-BASED: derived from open-interest changes and an assumed leverage mix. "
        "Exchanges do not publish per-position leverage. Magnitude, not measurement."
    )
    return "\n".join(lines)


def _news_block(news: tuple[dict[str, Any], ...]) -> str:
    if not news:
        return "RECENT HEADLINES: none found for this asset."
    lines = ["RECENT HEADLINES (may be irrelevant or already priced in — judge before leaning on them):"]
    for article in news:
        lines.append(f"  - {article.get('title')}")
    return "\n".join(lines)


def build_squeeze_prompt(context: SqueezeContext) -> str:
    """Render the gathered context into one labeled prompt block."""
    side = (
        "SHORT SQUEEZE (shorts forced to buy back)"
        if context.direction == "short"
        else ("LONG FLUSH (longs forced to sell out)")
    )
    feature_lines = "\n".join(
        f"  {name}={_fmt(value, digits=4)}" for name, value in sorted(context.features.items()) if value is not None
    )
    band_line = f"BAND: {context.band}"
    if context.heuristic_band and context.heuristic_band != context.band:
        band_line += f" (heuristic score alone would say: {context.heuristic_band})"

    return "\n\n".join(
        [
            f"SYMBOL: {context.symbol} on {context.exchange}",
            f"DIRECTION UNDER ASSESSMENT: {side}",
            f"LAST CLOSE: {_fmt(context.last_close, digits=6)}",
            f"EVIDENCE SCORE: {_fmt(context.score, digits=4)} (0 to 1, ordering device)\n{band_line}",
            _probability_block(context.probability),
            _tape_block(context.tape, direction=context.direction),
            _expected_move_block(context.expected_move, direction=context.direction),
            _plan_block(context.plan, direction=context.direction),
            _components_block(context.components),
            _fuel_block(context.fuel),
            f"RAW FEATURES:\n{feature_lines or '  none'}",
            (
                "UNAVAILABLE EVIDENCE BLOCKS: " + ", ".join(context.gaps)
                if context.gaps
                else "UNAVAILABLE EVIDENCE BLOCKS: none"
            ),
            _news_block(context.news),
        ]
    )


def _batch_member_block(context: SqueezeContext, index: int) -> str:
    """One symbol's compact card inside a comparative prompt.

    Deliberately narrower than the single-symbol prompt: the comparison needs
    the separating facts, and a dozen full evidence dumps would bury them.
    """
    probability = context.probability
    prob_line = "no calibrated probability (ordering score only)"
    if probability.get("calibrated"):
        head = (probability.get("horizons") or {}).get("24") or {}
        flag = " EXTRAPOLATED" if head.get("extrapolated") else ""
        prob_line = (
            f"P24={_fmt(head.get('probability'), digits=4)}"
            f" base={_fmt(head.get('base_rate'), digits=4)}"
            f" ({_lift_phrase(head.get('lift'))}){flag}"
        )
    # 24h only in the comparative view: the ranking question is "which of these
    # is most compelling", and a second horizon per candidate doubles the block
    # without changing the answer.
    move = (context.expected_move or {}).get("24") or {}
    move_line = (
        f"if it fires, typically {_fmt(move.get('typical_pct'))}%"
        f" (range {_fmt(move.get('low_pct'))}-{_fmt(move.get('high_pct'))}%,"
        f" quiet bars {_fmt(move.get('quiet_pct'))}%)"
        if move
        else "move size unavailable"
    )
    top_components = sorted(context.components, key=lambda c: -abs(float(c.get("value") or 0.0)))[:4]
    evidence = "; ".join(str(c.get("note")) for c in top_components) or "no components"
    fuel_5 = (context.fuel.get("notional_usd") or [0.0, 0.0])[1:2]
    gaps = ", ".join(context.gaps) if context.gaps else "none"
    tape = context.tape or {}
    tape_line = (
        f"{tape.get('status', 'unknown')} — travelled {_fmt(tape.get('excursion_pct'))}% of a "
        f"{_fmt(tape.get('threshold_pct'))}% qualifying move"
        f" ({_fmt(tape.get('progress'))} spent), volume {_fmt(tape.get('volume_ratio'))}x median"
        if tape
        else "unavailable"
    )
    plan = context.plan or {}
    targets = ", ".join(_fmt(t.get("price"), digits=6) for t in (plan.get("targets") or []))
    plan_line = (
        f"entry {_fmt((plan.get('entry') or {}).get('price'), digits=6)}"
        f" stop {_fmt((plan.get('stop') or {}).get('price'), digits=6)}"
        f" targets {targets or 'n/a'}"
        f" (R:R {_fmt(plan.get('risk_reward'))})"
        if plan
        else "unavailable"
    )
    return (
        f"{index}. {context.symbol}\n"
        f"   last close={_fmt(context.last_close, digits=6)}\n"
        f"   score={_fmt(context.score, digits=4)} band={context.band}\n"
        f"   {prob_line}\n"
        f"   tape (measured): {tape_line}\n"
        f"   move if it fires: {move_line}\n"
        f"   measured level plan: {plan_line}\n"
        f"   fuel_within_5pct={_fmt(fuel_5[0] if fuel_5 else None, digits=0)} USD (assumption-based)\n"
        f"   top evidence: {evidence}\n"
        f"   missing feeds: {gaps}"
    )


def build_batch_prompt(contexts: list[SqueezeContext], *, direction: str) -> str:
    """Render several symbols into one comparative prompt."""
    side = (
        "SHORT SQUEEZE (shorts forced to buy back)"
        if direction == "short"
        else ("LONG FLUSH (longs forced to sell out)")
    )
    members = "\n\n".join(_batch_member_block(c, i + 1) for i, c in enumerate(contexts))
    return (
        f"DIRECTION UNDER ASSESSMENT: {side}\n"
        f"CANDIDATES: {len(contexts)} symbols from the same hourly scan, listed in the scan's own "
        f"ranking order (highest evidence score first).\n\n"
        f"{members}\n\n"
        f"Rank all {len(contexts)} by strength of evidence and name which is most compelling."
    )


def _scrub_levels(payload: dict[str, Any], *, direction: str, last_close: float, symbol: str) -> None:
    """Blank a level set that is not internally consistent, in place.

    Dropped rather than fatal: the operator paid for the narrative as well, and
    an analysis rendered without a level column is still worth reading. What is
    NOT acceptable is a stop on the wrong side of the entry rendered beside a
    measured plan — the two would look like alternatives when one of them is
    simply wrong.
    """
    entry = float(payload.get("suggested_entry_price") or 0.0)
    stop = float(payload.get("suggested_stop_price") or 0.0)
    targets = [float(t) for t in (payload.get("suggested_target_prices") or [])]
    if coherent_levels(entry=entry, stop=stop, targets=targets, direction=direction, last_close=last_close):
        # Nearest first, so the client can render them in the order they'd be hit.
        payload["suggested_target_prices"] = sorted(targets, reverse=direction != "short")
        return
    if entry or stop or targets:
        logger.info(
            "squeeze_analysis_levels_discarded",
            symbol=symbol,
            direction=direction,
            entry=entry,
            stop=stop,
            targets=targets,
            last_close=last_close,
        )
    payload["suggested_entry_price"] = 0.0
    payload["suggested_stop_price"] = 0.0
    payload["suggested_target_prices"] = []


class SqueezeAnalyzer:
    """Runs one structured LLM analysis per operator request (no persistence)."""

    def __init__(
        self,
        *,
        resolve_backend: BackendResolver,
        prompt_version: str = "squeeze-v1",
        max_tokens: int = 1600,
    ) -> None:
        self._resolve_backend = resolve_backend
        self._prompt_version = prompt_version
        self._max_tokens = max_tokens

    async def analyze_batch(
        self,
        contexts: list[SqueezeContext],
        *,
        direction: str,
        backend: str | None = None,
        model: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> dict[str, Any]:
        """One structured call comparing several symbols from the same scan."""
        llm, model, backend_name = await self._resolve_backend(backend, model)
        result = await llm.structured_call(
            system=localize_system(_BATCH_SYSTEM, language),
            user=build_batch_prompt(contexts, direction=direction),
            tool_name=_BATCH_TOOL,
            input_schema=squeeze_batch_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = SqueezeBatchAnalysis.model_validate(result.data)
        payload = analysis.model_dump(mode="json")
        payload["disclaimer"] = RESEARCH_DISCLAIMER
        closes = {c.symbol: c.last_close for c in contexts}
        for candidate in payload.get("ranking") or []:
            _scrub_levels(
                candidate,
                direction=direction,
                last_close=closes.get(str(candidate.get("symbol")), 0.0),
                symbol=str(candidate.get("symbol")),
            )
        logger.info(
            "squeeze_batch_analysis_completed",
            symbols=len(contexts),
            direction=direction,
            strongest=payload.get("strongest_symbol"),
            backend=backend_name,
        )
        return {
            "direction": direction,
            "symbols": [c.symbol for c in contexts],
            "analysis": payload,
            "backend": backend_name,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(f"{self._prompt_version}-batch", language),
            "snapshot_generated_at": get_clock().now().isoformat(),
        }

    async def analyze(
        self,
        context: SqueezeContext,
        *,
        backend: str | None = None,
        model: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> dict[str, Any]:
        llm, model, backend_name = await self._resolve_backend(backend, model)
        result = await llm.structured_call(
            system=localize_system(_SYSTEM, language),
            user=build_squeeze_prompt(context),
            tool_name=_TOOL,
            input_schema=squeeze_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = SqueezeAnalysis.model_validate(result.data)
        # The disclaimer is forced server-side: a model that rewrites or drops it
        # must not be able to ship a read without one.
        payload = analysis.model_dump(mode="json")
        payload["disclaimer"] = RESEARCH_DISCLAIMER
        _scrub_levels(payload, direction=context.direction, last_close=context.last_close, symbol=context.symbol)
        logger.info(
            "squeeze_analysis_completed",
            symbol=context.symbol,
            direction=context.direction,
            pressure=payload["pressure"],
            conviction=payload["conviction"],
            calibrated=bool(context.probability.get("calibrated")),
            backend=backend_name,
        )
        return {
            "symbol": context.symbol,
            "exchange": context.exchange,
            "direction": context.direction,
            "analysis": payload,
            "backend": backend_name,
            "model": result.model_id or model,
            # The dashboard's shared analysis-modal shell keys its cache display
            # off this field; without it a cached run renders with no timestamp.
            "snapshot_generated_at": get_clock().now().isoformat(),
            "prompt_version": localized_prompt_version(self._prompt_version, language),
        }
