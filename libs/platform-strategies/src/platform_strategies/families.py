"""Family templates: the knobs a user may set when creating a strategy.

A template lists, per evaluator family, the parameters its evaluator reads,
each with bounds, a step and a textbook default. The dashboard builds its
"new strategy" form from these, the gateway checks a submitted strategy
against them, and the seed catalog takes its bounds from here, so the three
cannot drift apart. Families without a per-bar evaluator (pairs trading needs
two legs) have no template and cannot be created from the dashboard.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: Candle intervals a strategy may declare; the market-data service stores these.
STRATEGY_INTERVALS: tuple[str, ...] = ("1m", "5m", "15m", "1h", "4h", "1d")


@dataclass(frozen=True)
class ParameterSpec:
    """One tunable parameter: its bounds, step, default and whether it is whole."""

    name: str
    minimum: float
    maximum: float
    step: float
    default: float
    description: str
    integer: bool = False

    def check(self, value: Any) -> str | None:
        """Return why ``value`` is not acceptable, or None when it is."""
        if isinstance(value, bool) or not isinstance(value, int | float):
            return f"{self.name}: must be a number"
        if self.integer and value != int(value):
            return f"{self.name}: must be a whole number"
        if not self.minimum <= value <= self.maximum:
            return f"{self.name}: must be between {self.minimum:g} and {self.maximum:g}"
        return None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "min": self.minimum,
            "max": self.maximum,
            "step": self.step,
            "default": self.default,
            "integer": self.integer,
            "description": self.description,
        }


@dataclass(frozen=True)
class FamilyTemplate:
    """A strategy family a user may instantiate, with its parameters."""

    family: str
    label: str
    description: str
    parameters: tuple[ParameterSpec, ...]
    regimes: tuple[str, ...]
    default_interval: str = "1h"
    #: Built from a description (the rules family), not from a slider form.
    described: bool = False

    def defaults(self) -> dict[str, float]:
        return {p.name: p.default for p in self.parameters}

    def as_dict(self) -> dict[str, Any]:
        return {
            "family": self.family,
            "label": self.label,
            "description": self.description,
            "parameters": [p.as_dict() for p in self.parameters],
            "regimes": list(self.regimes),
            "default_interval": self.default_interval,
            "described": self.described,
        }


_ATR_STOP = ParameterSpec("atr_multiplier", 1.0, 3.0, 0.5, 1.5, "Stop distance in multiples of ATR(14)")
_REWARD_RISK = ParameterSpec("reward_risk_ratio", 1.0, 3.0, 0.5, 2.0, "Take-profit distance over stop distance")

_MOMENTUM_PARAMETERS = (
    ParameterSpec("rsi_upper", 55, 80, 5, 70, "Enter long only while RSI(14) is below this"),
    ParameterSpec("rsi_lower", 20, 45, 5, 30, "Exit when RSI(14) falls below this"),
    _ATR_STOP,
    _REWARD_RISK,
)

_TEMPLATES: tuple[FamilyTemplate, ...] = (
    FamilyTemplate(
        family="momentum",
        label="Momentum (RSI, SMA, MACD)",
        description="Long while price is above SMA(50), MACD is positive and RSI(14) is not overbought.",
        parameters=_MOMENTUM_PARAMETERS,
        regimes=("trending_up", "trending_down"),
    ),
    FamilyTemplate(
        family="trend_following",
        label="Trend following",
        description="The momentum rules on a slower interval, held while the trend lasts.",
        parameters=_MOMENTUM_PARAMETERS,
        regimes=("trending_up", "trending_down"),
        default_interval="4h",
    ),
    FamilyTemplate(
        family="mean_reversion",
        label="Mean reversion (Bollinger)",
        description="Fade closes outside the Bollinger(20, 2) bands when RSI(14) confirms.",
        parameters=(
            ParameterSpec("rsi_oversold", 15, 40, 5, 30, "Long only when RSI(14) is below this"),
            ParameterSpec("rsi_overbought", 60, 85, 5, 70, "Short only when RSI(14) is above this"),
            ParameterSpec("bb_pct_b_lower", -0.2, 0.2, 0.05, 0.0, "Long when Bollinger %B is below this"),
            ParameterSpec("bb_pct_b_upper", 0.8, 1.2, 0.05, 1.0, "Short when Bollinger %B is above this"),
        ),
        regimes=("ranging",),
    ),
    FamilyTemplate(
        family="breakout",
        label="Volatility breakout",
        description="Enter when price closes above the upper Bollinger band on above-average volume.",
        parameters=(
            ParameterSpec("volume_ratio_threshold", 1.0, 3.0, 0.25, 1.5, "Volume over its average needed to confirm"),
            ParameterSpec("atr_multiplier", 1.0, 3.0, 0.5, 2.0, "Stop distance in multiples of ATR(14)"),
            _REWARD_RISK,
        ),
        regimes=("breakout", "trending_up"),
    ),
    FamilyTemplate(
        family="tsmom",
        label="Time-series momentum",
        description="Hold the sign of the trailing return over the lookback window.",
        parameters=(
            ParameterSpec("lookback_bars", 24, 720, 24, 168, "Bars in the trailing return", integer=True),
            ParameterSpec("entry_threshold", 0.0, 0.05, 0.01, 0.0, "Minimum absolute return to take a side"),
            ParameterSpec("stop_loss_pct", 0.05, 0.20, 0.05, 0.10, "Stop as a fraction of the entry price"),
        ),
        regimes=("trending_up", "trending_down", "breakout"),
    ),
    FamilyTemplate(
        family="rules",
        label="Described rules",
        description="Rules drafted from a description: indicator comparisons, a stop and an optional target.",
        parameters=(),
        # Every regime: a described rule set says nothing about regimes, and an empty list matches none.
        regimes=("trending_up", "trending_down", "ranging", "breakout", "neutral"),
        described=True,
    ),
)

#: Templates by family name.
FAMILY_TEMPLATES: dict[str, FamilyTemplate] = {t.family: t for t in _TEMPLATES}


def get_template(family: str) -> FamilyTemplate | None:
    """The template for ``family``, or None when it cannot be created from a form."""
    return FAMILY_TEMPLATES.get(family)


def validate_parameters(family: str, parameters: dict[str, Any]) -> list[str]:
    """Every reason ``parameters`` do not fit the family's template, as ``field: reason``."""
    template = get_template(family)
    if template is None:
        return [f"family: no template for {family!r}"]
    if template.described:
        from platform_strategies.rules import validate_rules

        return validate_rules(parameters)
    known = {p.name for p in template.parameters}
    errors = [f"{name}: not a parameter of {family}" for name in sorted(parameters.keys() - known)]
    for spec in template.parameters:
        if spec.name not in parameters:
            errors.append(f"{spec.name}: required")
            continue
        problem = spec.check(parameters[spec.name])
        if problem is not None:
            errors.append(problem)
    return errors


def parameter_bounds(family: str) -> dict[str, dict[str, float]]:
    """The family's bounds in the registry's ``parameter_bounds`` shape."""
    template = get_template(family)
    if template is None:
        return {}
    return {
        p.name: {"min": p.minimum, "max": p.maximum, "step": p.step, "default": p.default} for p in template.parameters
    }
