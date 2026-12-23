"""The ``rules`` family: a strategy written as data, usually drafted from a description.

A rule set compares indicators from a fixed list, groups the comparisons with
``all``/``any``, and places a stop and an optional target. It is data only:
no model-written code runs. Callers pass the bar window under ``HISTORY_KEY``
(oldest first, decision bar last) and, when known, the held side under
``POSITION_KEY``. The evaluator reads only the last ``max_lookback + 1`` bars,
so a backtest and the runner given the same bars decide the same.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from platform_strategies import indicators as ind
from platform_strategies.signals import StrategySignal

HISTORY_KEY = "_bars"
POSITION_KEY = "_position"
LOOKBACK_CAP = 1500
#: Recursive indicators (EMA, RSI, ATR, MACD) settle within this many periods.
_SETTLE = 4

_PLAIN = frozenset({"close", "open", "high", "low", "volume", "macd", "macd_signal", "macd_histogram"})
_PERIOD = frozenset({"sma", "ema", "rsi", "atr", "volume_ratio", "return", "highest", "lowest"})
_BANDS = frozenset({"bb_upper", "bb_lower", "bb_pct_b"})
INDICATORS = tuple(sorted(_PLAIN | _PERIOD | _BANDS))
Op = Literal["<", "<=", ">", ">=", "crosses_above", "crosses_below"]
_NO_ENTRY = "need entry_long or entry_short"
_KIND_RANGE = {"pct": (0.002, 0.5), "atr": (0.5, 10.0), "r": (0.5, 10.0)}


class Operand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    value: float | None = None
    indicator: str | None = None
    period: int | None = Field(default=None, ge=2, le=500)
    std: float | None = Field(default=None, ge=0.5, le=4.0)

    @field_validator("indicator")
    @classmethod
    def _known(cls, name: str | None) -> str | None:
        if name is not None and name not in INDICATORS:
            raise ValueError(f"unknown indicator {name!r}; use one of {', '.join(INDICATORS)}")
        return name

    @model_validator(mode="after")
    def _shape(self) -> Operand:
        if (self.value is None) == (self.indicator is None):
            raise ValueError("give either value or indicator")
        name = self.indicator
        if name is None:
            if self.period is not None or self.std is not None:
                raise ValueError("a value takes no period or std")
            return self
        if name in _PERIOD | _BANDS and self.period is None:
            raise ValueError(f"{name} needs a period")
        if name in _BANDS and self.std is None:
            raise ValueError(f"{name} needs a std")
        if name in _PLAIN and (self.period is not None or self.std is not None):
            raise ValueError(f"{name} takes no period or std")
        if name in _PERIOD and self.std is not None:
            raise ValueError(f"{name} takes no std")
        return self


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    left: Operand
    op: Op
    right: Operand

    @model_validator(mode="after")
    def _not_two_values(self) -> Condition:
        if self.left.value is not None and self.right.value is not None:
            raise ValueError("compare at least one indicator")
        return self


class Group(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["all", "any"]
    conditions: list[Condition] = Field(min_length=1, max_length=6)


class Barrier(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["pct", "atr", "r"]
    value: float
    period: int | None = Field(default=None, ge=2, le=500)

    @model_validator(mode="after")
    def _range(self) -> Barrier:
        low, high = _KIND_RANGE[self.kind]
        if not low <= self.value <= high:
            raise ValueError(f"{self.kind} value must be between {low:g} and {high:g}")
        if self.kind == "atr" and self.period is None:
            raise ValueError("atr needs a period")
        if self.kind != "atr" and self.period is not None:
            raise ValueError(f"{self.kind} takes no period")
        return self


class RuleSet(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    entry_long: Group | None = None
    entry_short: Group | None = None
    exit_long: Group | None = None
    exit_short: Group | None = None
    stop: Barrier
    target: Barrier | None = None
    exit_method: Literal["fixed_pct"] | None = None

    @model_validator(mode="after")
    def _entry_and_stop(self) -> RuleSet:
        if self.entry_long is None and self.entry_short is None:
            raise ValueError(_NO_ENTRY)
        if self.stop.kind == "r":
            raise ValueError("stop: r is a target kind only")
        return self


def validate_rules(params: dict[str, Any]) -> list[str]:
    """Every problem with ``params`` as a rule set, as ``field: reason``."""
    fields = _rule_fields(params)
    try:
        RuleSet.model_validate(fields)
    except ValidationError as e:
        problems = [_problem(err) for err in e.errors()]
        # The model's own checks run only once every field parses; say this one anyway.
        if (
            fields.get("entry_long") is None
            and fields.get("entry_short") is None
            and not any(_NO_ENTRY in p for p in problems)
        ):
            problems.append(f"rules: {_NO_ENTRY}")
        return problems
    return []


def _problem(err: Any) -> str:
    field = ".".join(str(p) for p in err["loc"]) or "rules"
    message = str(err["msg"]).removeprefix("Value error, ")
    return f"{field}: {message}"


def _rule_fields(params: dict[str, Any]) -> dict[str, Any]:
    """The rule set inside strategy parameters, without what callers inject."""
    return {
        k: v
        for k, v in params.items()
        if not k.startswith("_") and k not in ("strategy_id", "strategy_version", "symbol")
    }


# ---------------------------------------------------------------- lookback


def _operand_lookback(o: Operand) -> int:
    name, p = o.indicator, o.period or 0
    if name is None or name in ("close", "open", "high", "low", "volume"):
        return 1
    if name in ("macd", "macd_signal", "macd_histogram"):
        return _SETTLE * 26 + 9
    if name in ("ema", "rsi"):
        return _SETTLE * p + 1
    if name == "atr":
        return _SETTLE * p + 1
    if name in ("return", "highest", "lowest"):
        return p + 1
    return p


def _groups(rules: RuleSet) -> list[Group]:
    return [g for g in (rules.entry_long, rules.entry_short, rules.exit_long, rules.exit_short) if g is not None]


def max_lookback(rules: RuleSet) -> int:
    """Bars one evaluation reads, decision bar included (crosses read one more)."""
    sizes = [_operand_lookback(o) for g in _groups(rules) for c in g.conditions for o in (c.left, c.right)]
    sizes += [_SETTLE * b.period + 1 for b in (rules.stop, rules.target) if b is not None and b.period]
    return min(max(sizes), LOOKBACK_CAP)


# ---------------------------------------------------------------- evaluation


def rules_inputs(params: dict[str, Any], series: dict[str, list[float]], position: str | None) -> dict[str, Any]:
    """What a caller adds to ``strategy_params`` for a ``rules`` strategy.

    ``series`` holds ``open/high/low/close/volume`` oldest first, decision bar
    last; only the bars an evaluation reads are passed on. The backtest and
    the runner both call this, so they hand the evaluator the same window.
    """
    keep = max_lookback(RuleSet.model_validate(_rule_fields(params))) + 1
    return {HISTORY_KEY: {k: v[-keep:] for k, v in series.items()}, POSITION_KEY: position}


def bars_needed(params: dict[str, Any]) -> int:
    """Bars a caller must load for one decision: the lookback, the previous bar and one spare."""
    return min(max_lookback(RuleSet.model_validate(_rule_fields(params))) + 2, LOOKBACK_CAP)


Bars = dict[str, list[float]]


def _atr(bars: Bars, period: int) -> float | None:
    return ind.compute_atr(bars["high"], bars["low"], bars["close"], period)


def _value(o: Operand, bars: Bars) -> float | None:
    """The operand on the last bar of ``bars``."""
    if o.value is not None:
        return o.value
    name, p, closes = o.indicator, o.period or 0, bars["close"]
    if name in ("close", "open", "high", "low", "volume"):
        return bars[name][-1]
    if name == "sma":
        return ind.compute_sma(closes, p)
    if name == "ema":
        return ind.compute_ema(closes, p)
    if name == "rsi":
        return ind.compute_rsi(closes, p)
    if name == "atr":
        return _atr(bars, p)
    if name in _BANDS:
        bands = ind.compute_bbands(closes, p, o.std or 2.0)
        return None if bands is None else bands[{"bb_upper": "upper", "bb_lower": "lower", "bb_pct_b": "pct_b"}[name]]
    if name in ("macd", "macd_signal", "macd_histogram"):
        macd = ind.compute_macd(closes)
        return (
            None
            if macd is None
            else macd[{"macd": "macd", "macd_signal": "signal", "macd_histogram": "histogram"}[name]]
        )
    if name == "volume_ratio":
        average = ind.compute_sma(bars["volume"], p)
        return None if not average else bars["volume"][-1] / average
    if name == "return":
        if len(closes) < p + 1 or closes[-(p + 1)] == 0:
            return None
        return closes[-1] / closes[-(p + 1)] - 1.0
    if name in ("highest", "lowest"):
        series = bars["high" if name == "highest" else "low"][-(p + 1) : -1]
        if len(series) < p:
            return None
        return max(series) if name == "highest" else min(series)
    return None


def _compare(left: float, op: str, right: float) -> bool:
    return {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}[op]


def _holds(c: Condition, now: Bars, before: Bars | None) -> bool:
    left, right = _value(c.left, now), _value(c.right, now)
    if left is None or right is None:
        return False
    if c.op in ("crosses_above", "crosses_below"):
        if before is None:
            return False
        was_left, was_right = _value(c.left, before), _value(c.right, before)
        if was_left is None or was_right is None:
            return False
        if c.op == "crosses_above":
            return was_left <= was_right and left > right
        return was_left >= was_right and left < right
    return _compare(left, c.op, right)


def _fires(group: Group | None, now: Bars, before: Bars | None) -> bool:
    if group is None:
        return False
    results = (_holds(c, now, before) for c in group.conditions)
    return all(results) if group.mode == "all" else any(results)


def _windows(history: Bars, lookback: int) -> tuple[Bars, Bars | None] | None:
    n = len(history["close"])
    if n < lookback:
        return None
    now = {k: list(v[n - lookback :]) for k, v in history.items()}
    before = {k: list(v[n - 1 - lookback : n - 1]) for k, v in history.items()} if n > lookback else None
    return now, before


def _distance(barrier: Barrier, ref: Decimal, bars: Bars, stop_distance: Decimal | None) -> Decimal | None:
    if barrier.kind == "pct":
        return ref * Decimal(str(barrier.value))
    if barrier.kind == "atr":
        atr = _atr(bars, barrier.period or 14)
        return None if atr is None else Decimal(str(atr)) * Decimal(str(barrier.value))
    return None if stop_distance is None else stop_distance * Decimal(str(barrier.value))


class RulesEvaluator:
    """Entries, exits, stop and target from a ``RuleSet`` in ``strategy_params``."""

    def evaluate(self, features: dict[str, float], strategy_params: dict[str, Any]) -> StrategySignal | None:
        history = strategy_params.get(HISTORY_KEY)
        if not isinstance(history, dict) or not history.get("close"):
            return None
        rules = RuleSet.model_validate(_rule_fields(strategy_params))
        windows = _windows(history, max_lookback(rules))
        if windows is None:
            return None
        now, before = windows
        position = strategy_params.get(POSITION_KEY)
        common = {
            "strategy_id": strategy_params.get("strategy_id", ""),
            "strategy_version": strategy_params.get("strategy_version", "1.0.0"),
            "symbol": strategy_params.get("symbol", ""),
            "confidence": 0.6,
        }
        if position in ("long", "short"):
            exit_group = rules.exit_long if position == "long" else rules.exit_short
            if not _fires(exit_group, now, before):
                return None
            return StrategySignal(
                **common,
                direction=f"close_{position}",
                entry_price=None,
                stop_loss=None,
                take_profit=None,
                rationale=f"rules: exit_{position} fired",
            )
        long_fires, short_fires = _fires(rules.entry_long, now, before), _fires(rules.entry_short, now, before)
        if long_fires == short_fires:
            return None
        return self._entry(rules, "long" if long_fires else "short", now, common)

    @staticmethod
    def _entry(rules: RuleSet, side: str, bars: Bars, common: dict[str, Any]) -> StrategySignal | None:
        ref = Decimal(str(bars["close"][-1]))
        stop_distance = _distance(rules.stop, ref, bars, None)
        if stop_distance is None:
            return None
        sign = Decimal(1) if side == "long" else Decimal(-1)
        target = None
        if rules.target is not None:
            target_distance = _distance(rules.target, ref, bars, stop_distance)
            if target_distance is None:
                return None
            target = ref + sign * target_distance
        if rules.stop.kind == "pct" and rules.target is not None and rules.target.kind == "pct":
            # Keep the exact multiplicative form for percentage barriers.
            target = ref * (Decimal(1) + sign * Decimal(str(rules.target.value)))
        stop = (
            ref * (Decimal(1) - sign * Decimal(str(rules.stop.value)))
            if rules.stop.kind == "pct"
            else ref - sign * stop_distance
        )
        return StrategySignal(
            **common,
            direction=side,
            entry_price=ref,
            stop_loss=stop,
            take_profit=target,
            rationale=f"rules: entry_{side} fired",
        )


# ---------------------------------------------------------------- describe

_WORDS = {
    "en": {
        "close": "close",
        "open": "open",
        "high": "high",
        "low": "low",
        "volume": "volume",
        "macd": "MACD",
        "macd_signal": "MACD signal",
        "macd_histogram": "MACD histogram",
        "and": " and ",
        "or": " or ",
        "crosses_above": "crosses above",
        "crosses_below": "crosses below",
        "entry_long": "Long when {0}",
        "entry_short": "Short when {0}",
        "exit_long": "Close long when {0}",
        "exit_short": "Close short when {0}",
        "stop": "Stop: {0}",
        "target": "Target: {0}",
        "pct": "{0:g}% from entry",
        "atr": "{0:g} × ATR({1}) from entry",
        "r": "{0:g} × the stop distance",
        "volume_ratio": "volume / its {0}-bar average",
        "return": "return over {0} bars",
        "highest": "highest high of the previous {0} bars",
        "lowest": "lowest low of the previous {0} bars",
        "bb_upper": "upper Bollinger({0}, {1:g})",
        "bb_lower": "lower Bollinger({0}, {1:g})",
        "bb_pct_b": "Bollinger %B({0}, {1:g})",
    },
    "tr": {
        "close": "kapanış",
        "open": "açılış",
        "high": "en yüksek",
        "low": "en düşük",
        "volume": "hacim",
        "macd": "MACD",
        "macd_signal": "MACD sinyal",
        "macd_histogram": "MACD histogram",
        "and": " ve ",
        "or": " veya ",
        "crosses_above": "yukarı keser",
        "crosses_below": "aşağı keser",
        "entry_long": "Long aç: {0}",
        "entry_short": "Short aç: {0}",
        "exit_long": "Long kapat: {0}",
        "exit_short": "Short kapat: {0}",
        "stop": "Zarar durdur: {0}",
        "target": "Hedef: {0}",
        "pct": "girişten %{0:g}",
        "atr": "girişten {0:g} × ATR({1})",
        "r": "zarar durdurma mesafesinin {0:g} katı",
        "volume_ratio": "hacim / {0} mumluk ortalaması",
        "return": "{0} mumluk getiri",
        "highest": "önceki {0} mumun en yükseği",
        "lowest": "önceki {0} mumun en düşüğü",
        "bb_upper": "Bollinger üst({0}, {1:g})",
        "bb_lower": "Bollinger alt({0}, {1:g})",
        "bb_pct_b": "Bollinger %B({0}, {1:g})",
    },
}


def _say_operand(o: Operand, w: dict[str, str]) -> str:
    if o.indicator is None:
        return f"{o.value:g}"
    name = o.indicator
    if name in ("sma", "ema", "rsi", "atr"):
        return f"{name.upper()}({o.period})"
    if name in w:
        return w[name].format(o.period, o.std or 0.0)
    return name


def _say_condition(c: Condition, w: dict[str, str]) -> str:
    op = w.get(c.op, c.op)
    return f"{_say_operand(c.left, w)} {op} {_say_operand(c.right, w)}"


def _say_barrier(b: Barrier, w: dict[str, str]) -> str:
    value = b.value * 100 if b.kind == "pct" else b.value
    return w[b.kind].format(value, b.period)


def describe(rules: RuleSet, language: Literal["en", "tr"]) -> list[str]:
    """The rule set as the plain lines the dashboard shows."""
    w = _WORDS[language]
    lines = []
    for key in ("entry_long", "entry_short", "exit_long", "exit_short"):
        group: Group | None = getattr(rules, key)
        if group is not None:
            joiner = w["and"] if group.mode == "all" else w["or"]
            lines.append(w[key].format(joiner.join(_say_condition(c, w) for c in group.conditions)))
    lines.append(w["stop"].format(_say_barrier(rules.stop, w)))
    if rules.target is not None:
        lines.append(w["target"].format(_say_barrier(rules.target, w)))
    return lines
