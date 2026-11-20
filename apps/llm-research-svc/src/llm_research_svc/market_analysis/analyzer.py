"""Synchronous, on-demand analyzer for one trading pair's chart context.

One operator click → one structured LLM call → one server-validated
directional read. Mirrors the narrative-analysis feature: ephemeral (no
queue, no persistence — a re-click regenerates), async end to end, and the
gateway route carries the timeout that covers the slowest backend budget.

Safety: the output schema cannot express a trade instruction, the system
prompt forbids sizing/entries/exits, the disclaimer is forced server-side,
and hallucinated price calls are clamped against the observed last close.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language, localize_system, localized_prompt_version
from llm_research_svc.market_analysis.context import PairContext, TimeframeFacts
from llm_research_svc.market_analysis.models import (
    RESEARCH_DISCLAIMER,
    FusedOutlook,
    MarketPairAnalysis,
    clamp_price_calls,
    fused_outlook_json_schema,
    market_pair_json_schema,
)
from platform_models import EQUITY_EXCHANGES
from platform_observability import get_logger

logger = get_logger(__name__)

#: (client, model, backend_name) for one call. ``requested`` = per-request override.
BackendResolver = Callable[[str | None], Awaitable[tuple[LLMClient, str, str]]]

_PAIR_TOOL = "assess_pair_setup"
_FUSE_TOOL = "fuse_outlook"

_FUSE_SYSTEM = (
    "You are combining up to three INDEPENDENT reads of one trading pair into a final directional outlook: "
    "an AI technical analysis, an AI news synthesis, and a deterministic indicator bias.\n"
    "Rules you MUST follow:\n"
    "- This is monitoring/research interpretation ONLY. You must NOT give buy/sell "
    "instructions, position sizing, leverage, entries, exits, stop-losses or take-profits.\n"
    "- Weigh confluence: components pointing the same way justify a firmer lean; conflicts "
    "lower confidence (name them in 'conflicts'). 'uncertain' is a valid final answer.\n"
    "- Reason only from the provided component reads; never invent prices, numbers or facts.\n"
    "- A missing component is missing evidence, not agreement.\n"
    "- Answer via the tool."
)

_PAIR_RULES = (
    "Rules you MUST follow:\n"
    "- This is monitoring/research interpretation ONLY. You must NOT give buy/sell "
    "instructions, position sizing, leverage, entries, exits, stop-losses or take-profits.\n"
    "- 'direction' is a directional LEAN with a confidence and horizon, not an order. "
    "Zones are areas of interest (accumulation/distribution), not orders.\n"
    "- Reason only from the provided data; never invent prices, numbers or facts. Every "
    "support/resistance/zone price MUST lie inside (or very near) the provided price ranges — "
    "prefer the computed levels and pivots you were given.\n"
    "- Write prices as full absolute numbers in the quote currency exactly as they appear in the "
    "data (e.g. 62394.0) — NEVER abbreviated to thousands (62.4), never with k/K/M suffixes. "
    "Prices far outside the provided ranges are discarded.\n"
    "- Weigh timeframes together: a 1h bounce inside a 1d downtrend is a countertrend move.\n"
    "- News may be irrelevant or already priced in — judge relevance before leaning on it, and "
    "leave news_read empty when nothing is material.\n"
    "- Be skeptical: overextended RSI, strength into resistance, and crowded moves often mark "
    "late entries rather than momentum. Express uncertainty freely (direction 'uncertain' is a "
    "valid answer). Always name what would invalidate your read.\n"
    "- Answer via the tool."
)

_PAIR_SYSTEM = "You are a skeptical crypto technical analyst reading ONE trading pair's chart context.\n" + _PAIR_RULES

#: Equities lane E2.7 — same advisory-only analyst with equity framing:
#: session-gap awareness, delayed feed, and no perp/funding vocabulary.
_EQUITY_SYSTEM = (
    "You are a skeptical equity technical analyst reading ONE US stock's chart context.\n"
    + _PAIR_RULES
    + "\nEquity-specific context:\n"
    "- Bars cover exchange trading sessions: overnight and weekend gaps are normal; a gap "
    "through a level is weaker evidence than a traded rejection of it.\n"
    "- The data feed is delayed ~16 minutes by design; the newest bar may lag near the open.\n"
    "- There is no perp funding or open interest here — do not reason about leverage mechanics."
)


def _system_for(exchange: str) -> str:
    return _EQUITY_SYSTEM if exchange in EQUITY_EXCHANGES else _PAIR_SYSTEM


def _prompt_version_for(exchange: str, default: str) -> str:
    """Venue-tagged prompt version so calibration can segment equity reads."""
    return "market-equity-v1" if exchange in EQUITY_EXCHANGES else default


def _fmt(value: float | None, *, digits: int = 2, suffix: str = "") -> str:
    # No thousands separators on purpose: the model copies these numbers back
    # as JSON floats, and "62,394.00" invites a small model to emit 62.394.
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}{suffix}"


def _timeframe_block(tf: TimeframeFacts) -> str:
    return (
        f"- {tf.interval}: close {_fmt(tf.last_close)}, change {_fmt(tf.change_pct, suffix='%')}, "
        f"range {_fmt(tf.range_low)}–{_fmt(tf.range_high)}, ATR14 {_fmt(tf.atr14)}, "
        f"RSI14 {_fmt(tf.rsi14, digits=1)}, EMA20 {_fmt(tf.ema20)}, EMA50 {_fmt(tf.ema50)}"
    )


def _levels_block(levels: dict[str, Any] | None) -> str:
    if levels is None:
        return "COMPUTED LEVELS: unavailable for this pair right now."
    lines = ["COMPUTED LEVELS (same engine the operator's chart shows):"]
    for level in levels.get("levels", []):
        lines.append(
            f"- {level.get('kind')}: {_fmt(level.get('price'))} "
            f"(touched {level.get('touches')}x, strength {level.get('strength')})"
        )
    for zone in levels.get("zones", []):
        lines.append(f"- {zone.get('kind')} zone: {_fmt(zone.get('low'))}–{_fmt(zone.get('high'))}")
    pivots = levels.get("pivots")
    if pivots:
        lines.append(
            f"- floor pivots ({pivots.get('period')}): PP {_fmt(pivots.get('pp'))}, "
            f"R1 {_fmt(pivots.get('r1'))}, R2 {_fmt(pivots.get('r2'))}, R3 {_fmt(pivots.get('r3'))}, "
            f"S1 {_fmt(pivots.get('s1'))}, S2 {_fmt(pivots.get('s2'))}, S3 {_fmt(pivots.get('s3'))}"
        )
    bias = levels.get("bias")
    if bias:
        notes = "; ".join(bias.get("notes", []))
        lines.append(f"- deterministic bias: {bias.get('direction')} (score {bias.get('score')}) — {notes}")
    return "\n".join(lines)


def _news_block(articles: tuple[dict[str, Any], ...], base_asset: str) -> str:
    if not articles:
        return f"RECENT NEWS: none mapped to {base_asset}."
    lines = [f"RECENT NEWS mapped to {base_asset} (newest first; may be irrelevant — judge):"]
    for article in articles:
        published = str(article.get("published_at") or "")[:16]
        relevance = article.get("relevance") or "?"
        lines.append(f"- [{published}] ({relevance}) {article.get('title')} — {article.get('publisher')}")
    return "\n".join(lines)


def build_pair_prompt(context: PairContext) -> str:
    """Render the gathered pair context into one labeled prompt block."""
    tf_lines = "\n".join(_timeframe_block(tf) for tf in context.timeframes)
    label = "STOCK" if context.exchange in EQUITY_EXCHANGES else "PAIR"
    return (
        f"{label}: {context.symbol} on {context.exchange} (as of {context.generated_at.isoformat()})\n"
        f"Last close: {_fmt(context.last_close)} | 24h {_fmt(context.change_24h_pct, suffix='%')} | "
        f"7d {_fmt(context.change_7d_pct, suffix='%')} | 30d {_fmt(context.change_30d_pct, suffix='%')}\n\n"
        f"TIMEFRAMES (from stored candles):\n{tf_lines}\n\n"
        f"{_levels_block(context.levels)}\n\n"
        f"{_news_block(context.articles, context.base_asset)}\n\n"
        "Give your directional lean with confidence and horizon, the key supports/resistances you "
        "consider load-bearing (with importance and rationale), any accumulation/distribution zones "
        "worth watching, catalysts and risks, and the invalidation condition for your read."
    )


def _fuse_component_block(name: str, component: dict[str, Any] | None, fields: list[tuple[str, str]]) -> str:
    if component is None:
        return f"{name}: not available."
    lines = [f"{name}:"]
    for key, label in fields:
        value = component.get(key)
        if value is None or value == "" or value == []:
            continue
        if isinstance(value, list):
            value = "; ".join(str(v) for v in value[:5])
        lines.append(f"- {label}: {value}")
    return "\n".join(lines)


def build_fuse_prompt(
    *,
    symbol: str,
    technical: dict[str, Any] | None,
    news: dict[str, Any] | None,
    bias: dict[str, Any] | None,
    last_close: float | None,
) -> str:
    """Render the cached component reads into one labeled fusion block."""
    close_line = f"Last close: {last_close:.2f}\n" if last_close is not None else ""
    blocks = [
        _fuse_component_block(
            "TECHNICAL AI ANALYSIS",
            technical,
            [
                ("direction", "direction"),
                ("confidence", "confidence"),
                ("horizon", "horizon"),
                ("summary", "summary"),
                ("technical_read", "technical read"),
                ("invalidation", "invalidation"),
            ],
        ),
        _fuse_component_block(
            "NEWS SYNTHESIS",
            news,
            [
                ("direction", "direction"),
                ("confidence", "confidence"),
                ("summary", "summary"),
                ("key_drivers", "key drivers"),
                ("risk_events", "risk events"),
            ],
        ),
        _fuse_component_block(
            "DETERMINISTIC INDICATOR BIAS",
            bias,
            [("direction", "direction"), ("score", "score (-1..1)"), ("notes", "notes")],
        ),
    ]
    return (
        f"PAIR: {symbol}\n{close_line}\n" + "\n\n".join(blocks) + "\n\n"
        "Fuse these component reads into one final directional lean with a confidence and horizon, "
        "naming where they agree and where they conflict."
    )


class MarketPairAnalyzer:
    """Runs one structured LLM analysis per operator request (no persistence)."""

    def __init__(
        self,
        *,
        resolve_backend: BackendResolver,
        prompt_version: str = "market-pair-v1",
        max_tokens: int = 1600,
    ) -> None:
        self._resolve_backend = resolve_backend
        self._prompt_version = prompt_version
        self._max_tokens = max_tokens

    async def analyze_pair(
        self,
        context: PairContext,
        *,
        requested_backend: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[MarketPairAnalysis, dict[str, str]]:
        llm, model, backend = await self._resolve_backend(requested_backend)
        result = await llm.structured_call(
            system=localize_system(_system_for(context.exchange), language),
            user=build_pair_prompt(context),
            tool_name=_PAIR_TOOL,
            input_schema=market_pair_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = MarketPairAnalysis.model_validate(result.data)
        raw_calls = len(analysis.key_supports) + len(analysis.key_resistances) + len(analysis.zones)
        analysis = clamp_price_calls(analysis, last_close=context.last_close)
        kept_calls = len(analysis.key_supports) + len(analysis.key_resistances) + len(analysis.zones)
        analysis = analysis.model_copy(update={"disclaimer": RESEARCH_DISCLAIMER})
        meta = {
            "backend": backend,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(
                _prompt_version_for(context.exchange, self._prompt_version), language
            ),
        }
        logger.info(
            "market_pair_analyzed",
            symbol=context.symbol,
            direction=analysis.direction.value,
            confidence=analysis.confidence,
            supports=len(analysis.key_supports),
            resistances=len(analysis.key_resistances),
            zones=len(analysis.zones),
            clamped_out=raw_calls - kept_calls,
            backend=backend,
        )
        return analysis, meta

    async def fuse_outlook(
        self,
        *,
        symbol: str,
        technical: dict[str, Any] | None,
        news: dict[str, Any] | None,
        bias: dict[str, Any] | None,
        last_close: float | None,
        requested_backend: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[FusedOutlook, dict[str, str]]:
        """One small structured call combining the cached component reads."""
        llm, model, backend = await self._resolve_backend(requested_backend)
        result = await llm.structured_call(
            system=localize_system(_FUSE_SYSTEM, language),
            user=build_fuse_prompt(symbol=symbol, technical=technical, news=news, bias=bias, last_close=last_close),
            tool_name=_FUSE_TOOL,
            input_schema=fused_outlook_json_schema(),
            model=model,
            max_tokens=800,
        )
        outlook = FusedOutlook.model_validate(result.data).model_copy(update={"disclaimer": RESEARCH_DISCLAIMER})
        meta = {
            "backend": backend,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(self._prompt_version, language),
        }
        logger.info(
            "outlook_fused",
            symbol=symbol,
            direction=outlook.direction.value,
            confidence=outlook.confidence,
            components=[name for name, c in (("technical", technical), ("news", news), ("bias", bias)) if c],
            backend=backend,
        )
        return outlook, meta
