"""Trend, breadth, and how much of the ranking to act on.

The output of this module is a **risk budget**: a number between zero and one
that multiplies position size. It never removes a company from the ranking.

That separation is the whole design. A screen that stops publishing in a
downturn has become a market-timing model, and the evidence on this platform is
that market-timing models built from trend alone do not survive contact with
costs. What survives is owning less of the same thing when the market is falling
and participation is narrow — a sizing decision, reversible, and wrong by
degrees rather than wrong outright.

Three inputs, each answering a different question:

**Trend** — is the market above its own two-hundred-day average? The crudest
regime signal there is, and the one that has held up best out of sample.

**Breadth** — how much of the market is participating? An index carried by five
names and one carried by five hundred print the same return, and the first is
the fragile one.

**Valuation** — what does the market pay above the risk-free alternative? This
is the slowest of the three and the one that says least about the next quarter,
so it moves the budget least.

No single input can take the budget to zero. Each is a partial, fallible read,
and a floor keeps the screen from being switched off by one indicator having a
bad month.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

#: Sessions in the trend average.
MA_WINDOW = 200

#: Never fully out. A zero budget is a market call, and the three inputs here are
#: not strong enough to justify one.
MIN_RISK_BUDGET = 0.25
MAX_RISK_BUDGET = 1.0

#: How much each input can move the budget away from full. They sum to 0.75, so
#: the worst possible reading of all three lands on the floor.
TREND_WEIGHT = 0.35
BREADTH_WEIGHT = 0.25
VALUATION_WEIGHT = 0.15

#: Breadth below this is a market where most names are already in a downtrend.
BREADTH_FLOOR = 0.40
#: Above this, participation is broad and the input asks for nothing.
BREADTH_CEILING = 0.60

#: An equity risk premium below this is a market paying little for equity risk.
#: Deliberately low: the premium is noisy and the input's weight is small.
ERP_FLOOR = 0.0
ERP_CEILING = 0.04


@dataclass(frozen=True)
class Regime:
    """What the market looks like, and how much of the screen to act on."""

    trend: str
    index_above_ma_pct: float | None
    breadth_above_200d: float | None
    equity_risk_premium: float | None
    risk_budget: float
    reason: str


def moving_average(closes: Sequence[float], *, window: int = MA_WINDOW) -> float | None:
    """``None`` rather than a shorter average when the history is short.

    A 60-day average called a 200-day average is a faster signal wearing a
    slower one's name, and it would flip regimes several times a year.
    """
    if len(closes) < window:
        return None
    return sum(closes[-window:]) / window


def classify_trend(close: float | None, ma: float | None) -> str:
    """``bull``, ``bear`` or ``unknown``. Unknown is a real answer here."""
    if close is None or ma is None:
        return "unknown"
    return "bull" if close >= ma else "bear"


def _scaled(value: float | None, *, low: float, high: float) -> float | None:
    """Map a value onto 0..1 across a band, or ``None`` if it is missing.

    ``None`` propagates rather than defaulting to the midpoint: an input that
    was not measured must not vote.
    """
    if value is None:
        return None
    if high <= low:
        return None
    return max(0.0, min(1.0, (value - low) / (high - low)))


def risk_budget(
    *,
    trend: str,
    breadth: float | None,
    equity_risk_premium: float | None,
) -> tuple[float, str]:
    """Combine the three reads into a size multiplier, with its reasoning.

    Each input subtracts from a full budget in proportion to how unfavourable it
    is. An input that could not be measured subtracts nothing — it does not get
    a vote, and it does not get counted as a bad one either.
    """
    budget = MAX_RISK_BUDGET
    reasons: list[str] = []

    if trend == "bear":
        budget -= TREND_WEIGHT
        reasons.append("index below its 200-day average")
    elif trend == "unknown":
        reasons.append("trend not measurable")

    breadth_score = _scaled(breadth, low=BREADTH_FLOOR, high=BREADTH_CEILING)
    if breadth_score is not None:
        penalty = BREADTH_WEIGHT * (1.0 - breadth_score)
        budget -= penalty
        if penalty > 0.01:
            reasons.append(f"narrow participation ({breadth:.0%} above their 200-day)")
    else:
        reasons.append("breadth not measurable")

    erp_score = _scaled(equity_risk_premium, low=ERP_FLOOR, high=ERP_CEILING)
    if erp_score is not None:
        penalty = VALUATION_WEIGHT * (1.0 - erp_score)
        budget -= penalty
        if penalty > 0.01:
            reasons.append(f"thin equity risk premium ({equity_risk_premium:.1%})")
    else:
        reasons.append("risk premium not measurable")

    budget = max(MIN_RISK_BUDGET, min(MAX_RISK_BUDGET, budget))
    if not reasons:
        reasons.append("trend, breadth and premium all favourable")
    return budget, "; ".join(reasons)


def assess(
    *,
    index_close: float | None,
    index_ma: float | None,
    breadth: float | None,
    equity_risk_premium: float | None,
) -> Regime:
    trend = classify_trend(index_close, index_ma)
    above = None
    if index_close is not None and index_ma is not None and index_ma > 0:
        above = (index_close - index_ma) / index_ma
    budget, reason = risk_budget(trend=trend, breadth=breadth, equity_risk_premium=equity_risk_premium)
    return Regime(
        trend=trend,
        index_above_ma_pct=above,
        breadth_above_200d=breadth,
        equity_risk_premium=equity_risk_premium,
        risk_budget=budget,
        reason=reason,
    )
