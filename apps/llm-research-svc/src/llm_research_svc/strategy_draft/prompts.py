"""What the model is told: the rules schema, its limits, and what it must not do."""

from __future__ import annotations

from typing import Any

from platform_strategies.families import STRATEGY_INTERVALS
from platform_strategies.rules import INDICATORS, RuleSet

from llm_research_svc.strategy_draft.models import DraftRequest

TOOL_NAME = "draft_rules_strategy"

_INDICATOR_LINES = {
    "close": "the bar's close",
    "open": "the bar's open",
    "high": "the bar's high",
    "low": "the bar's low",
    "volume": "the bar's volume",
    "sma": "simple moving average of closes (period)",
    "ema": "exponential moving average of closes (period)",
    "rsi": "Wilder RSI, 0-100 (period)",
    "atr": "average true range (period)",
    "bb_upper": "upper Bollinger band (period, std)",
    "bb_lower": "lower Bollinger band (period, std)",
    "bb_pct_b": "Bollinger %B, 0 at the lower band and 1 at the upper (period, std)",
    "macd": "MACD line, 12/26",
    "macd_signal": "MACD signal line, 9",
    "macd_histogram": "MACD minus its signal",
    "volume_ratio": "volume divided by its average over period bars (period)",
    "return": "fractional change of the close over period bars, 0.01 = 1% (period)",
    "highest": "highest high of the period bars before this one (period)",
    "lowest": "lowest low of the period bars before this one (period)",
}


def system_prompt() -> str:
    indicators = "\n".join(f"- `{name}`: {_INDICATOR_LINES[name]}" for name in INDICATORS)
    return f"""You turn a trader's description into a rules strategy for a paper-trading sandbox.
You answer only with data in the given schema. You never write code.

Rules:
- Groups: entry_long, entry_short, exit_long, exit_short. Each has mode "all" (and) or "any" (or)
  and 1-6 conditions. At least one entry group. Exits are optional.
- A condition is {{"left": operand, "op": op, "right": operand}}. op is one of <, <=, >, >=,
  crosses_above, crosses_below (crosses compare this closed bar with the previous one).
- An operand is {{"value": number}} or {{"indicator": name, ...its arguments}}.
- Indicators (never invent another one; anything else goes to unsupported):
{indicators}
- Every integer argument (period) is 2-500. std is 0.5-4.
- stop is required: {{"kind": "pct", "value": 0.002-0.5}} (fraction of the entry price) or
  {{"kind": "atr", "value": 0.5-10, "period": n}}. target is optional: the same kinds, or
  {{"kind": "r", "value": 0.5-10}} (a multiple of the stop distance).
- interval is one of {", ".join(STRATEGY_INTERVALS)}; symbol looks like BTC-USDT (crypto only).

Time:
- The shortest window is one closed 1m candle. Decisions are made on closed candles only,
  about 20-25 seconds after the candle closes, and orders fill on paper.
- A window shorter than one minute, a tick-level or order-book condition, or anything
  intrabar cannot be expressed. Put it in unsupported, saying what you used instead.
  Never round it silently: e.g. "rose 1% in the last 2 seconds" becomes return(1) > 0.01
  on 1m, with that substitution written in unsupported.

How the usual phrasings map (the subject of the sentence goes on the left):
- "price above the 50 average" -> {{"left": {{"indicator": "close"}}, "op": ">", "right": {{"indicator": "sma", "period": 50}}}}
- "RSI under 30" -> {{"left": {{"indicator": "rsi", "period": 14}}, "op": "<", "right": {{"value": 30}}}}
- "sell when RSI goes above 60" -> exit_long with
  {{"left": {{"indicator": "rsi", "period": 14}}, "op": ">", "right": {{"value": 60}}}}
  (60 is the level, not a period; RSI keeps the period it was given, 14 if none)
- "RSI crosses up through 30" -> {{"left": {{"indicator": "rsi", "period": 14}}, "op": "crosses_above", "right": {{"value": 30}}}}
- "rose 2% over the last 5 bars" -> {{"left": {{"indicator": "return", "period": 5}}, "op": ">", "right": {{"value": 0.02}}}}
- A window in days is a number of bars of the chosen interval: 50 days on 1d is 50; on 1h it is 1200,
  over the 500-bar limit, so use the longest fitting period, say so in unsupported, or suggest the 1d interval.

Also:
- assumptions: every value the description did not give and you chose (a stop, a period).
- unsupported: every part of the description the rules cannot express.
- name: a short name for the strategy.
- Write assumptions and unsupported in the language you are asked for."""


def user_prompt(request: DraftRequest, problems: list[str] | None = None) -> str:
    lines = [f"Language for assumptions and unsupported: {request.language}", f"Description:\n{request.text}"]
    if request.symbol:
        lines.append(f"Symbol (chosen by the user, use it): {request.symbol}")
    if request.interval:
        lines.append(f"Interval (chosen by the user, use it): {request.interval}")
    if problems:
        joined = "\n".join(f"- {p}" for p in problems)
        lines.append(f"Your previous answer was not valid. Fix exactly these problems:\n{joined}")
    return "\n\n".join(lines)


def _inline(node: Any, defs: dict[str, Any]) -> Any:
    """``node`` with every ``#/$defs/X`` reference replaced by its definition (the schema has no cycles)."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            return _inline(defs[ref.removeprefix("#/$defs/")], defs)
        return {k: _inline(v, defs) for k, v in node.items() if k != "$defs"}
    if isinstance(node, list):
        return [_inline(v, defs) for v in node]
    return node


def _rules_schema() -> dict[str, Any]:
    schema = RuleSet.model_json_schema()
    inlined: dict[str, Any] = _inline(schema, schema.get("$defs", {}))
    return inlined


def tool_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "name": {"type": "string", "maxLength": 120},
            "symbol": {"type": "string"},
            "interval": {"type": "string", "enum": list(STRATEGY_INTERVALS)},
            "rules": _rules_schema(),
            "assumptions": {"type": "array", "items": {"type": "string"}},
            "unsupported": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["name", "symbol", "interval", "rules", "assumptions", "unsupported"],
    }
