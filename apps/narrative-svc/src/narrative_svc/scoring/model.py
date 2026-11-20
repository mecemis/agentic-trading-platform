"""Token scoring model -- gate-then-score, pure and deterministic.

Two outputs per token:
* a **risk tier** (low / medium / high) from hard gates — liquidity, size and
  dilution overhang (FDV/MC). This is the durable, non-hype part: it keeps the
  book out of microcaps, illiquids and heavy-unlock tokens.
* a **composite score** in [0, 1] — a quality-adjusted attention score blending
  momentum, liquidity, size and low-dilution. Used to rank, NOT a validated
  alpha (the module is intelligence/monitoring, not a predictor).

All thresholds/weights are documented and versioned. Tune via the dataclasses.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum


class RiskTier(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass(frozen=True)
class TokenFeatures:
    market_cap: float
    volume_24h: float
    price_change_24h: float  # fraction, e.g. 0.05 == +5%
    fdv: float | None = None
    circulating_supply: float | None = None
    total_supply: float | None = None


def liquidity_ratio(f: TokenFeatures) -> float:
    """24h turnover relative to market cap (higher = more liquid for its size)."""
    return f.volume_24h / f.market_cap if f.market_cap else 0.0


def fdv_mcap_ratio(f: TokenFeatures) -> float | None:
    """FDV / market cap. > 1 means circulating < total -> dilution overhead ahead."""
    if f.fdv and f.market_cap:
        return f.fdv / f.market_cap
    return None


def float_ratio(f: TokenFeatures) -> float | None:
    if f.circulating_supply is not None and f.total_supply:
        return f.circulating_supply / f.total_supply
    return None


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


# --- unlock risk -------------------------------------------------------------
# Supply overhang = how much of the token's supply is not yet circulating and
# will dilute holders when it unlocks. Two free, already-ingested magnitude
# proxies (FDV/MC and float), plus an optional imminent-unlock *event* (timing)
# that a schedule source (e.g. CoinMarketCal) supplies. Higher = more risk.


@dataclass(frozen=True)
class UnlockEvent:
    """The nearest scheduled unlock cliff for a token."""

    days_until: int
    pct_of_float: float | None = None  # fraction of circulating supply unlocking (0.05 = 5%)


@dataclass(frozen=True)
class UnlockThresholds:
    fdv_full: float = 4.0  # FDV/MC at/above this == ~all supply still locked -> magnitude 1
    elevated: float = 0.33  # unlock_risk at/above -> not eligible for the LOW tier
    severe: float = 0.66  # unlock_risk at/above -> high risk / portfolio exclude
    event_horizon_days: int = 60  # unlocks beyond this contribute ~no acute risk
    event_full_pct: float = 0.05  # an unlock of >= this share of float is "full size"
    event_unknown_size: float = 0.6  # an imminent unlock of unknown size is elevated


DEFAULT_UNLOCK = UnlockThresholds()


def _event_risk(e: UnlockEvent, t: UnlockThresholds) -> float:
    if e.days_until > t.event_horizon_days:
        return 0.0
    proximity = 1.0 - (max(e.days_until, 0) / t.event_horizon_days)  # 0d -> 1, horizon -> 0
    size = t.event_unknown_size if e.pct_of_float is None else _clamp(e.pct_of_float / t.event_full_pct)
    return _clamp(proximity * size)


def unlock_risk(
    f: TokenFeatures, *, unlock_event: UnlockEvent | None = None, t: UnlockThresholds = DEFAULT_UNLOCK
) -> float:
    """Supply-overhang risk in [0, 1]. 0 == fully circulating / no known overhang;
    1 == almost all supply still to unlock or a large unlock is imminent."""
    risks: list[float] = []
    fdv_r = fdv_mcap_ratio(f)
    if fdv_r is not None:
        risks.append(_clamp((fdv_r - 1.0) / (t.fdv_full - 1.0)))  # 1x -> 0, 4x -> 1
    fr = float_ratio(f)
    if fr is not None:
        risks.append(_clamp(1.0 - fr))  # 100% float -> 0, 20% float -> 0.8
    magnitude = max(risks) if risks else 0.0  # conservative; unknown overhang -> 0
    acute = _event_risk(unlock_event, t) if unlock_event is not None else 0.0
    return _clamp(max(magnitude, acute))


def unlock_severity(risk: float, t: UnlockThresholds = DEFAULT_UNLOCK) -> str:
    if risk >= t.severe:
        return "severe"
    if risk >= t.elevated:
        return "elevated"
    return "low"


@dataclass(frozen=True)
class RiskThresholds:
    microcap_floor: float = 50_000_000.0  # below this = high risk (too small)
    midcap_floor: float = 500_000_000.0  # at/above this is eligible for low risk
    min_liquidity: float = 0.02  # 24h vol/mcap below this = illiquid (high risk)
    healthy_liquidity: float = 0.10  # at/above this is eligible for low risk


DEFAULT_RISK = RiskThresholds()


def risk_tier(
    f: TokenFeatures,
    t: RiskThresholds = DEFAULT_RISK,
    *,
    unlock_event: UnlockEvent | None = None,
    ut: UnlockThresholds = DEFAULT_UNLOCK,
) -> RiskTier:
    """Hard gates: microcap, illiquid, and severe unlock overhang -> high. Dilution
    is now the unlock-risk score (FDV/MC + float + imminent unlock), not raw FDV."""
    liq = liquidity_ratio(f)
    ur = unlock_risk(f, unlock_event=unlock_event, t=ut)

    if f.market_cap < t.microcap_floor:
        return RiskTier.HIGH
    if liq < t.min_liquidity:
        return RiskTier.HIGH
    if ur >= ut.severe:
        return RiskTier.HIGH

    if f.market_cap >= t.midcap_floor and liq >= t.healthy_liquidity and ur < ut.elevated:
        return RiskTier.LOW
    return RiskTier.MEDIUM


@dataclass(frozen=True)
class ScoreWeights:
    momentum: float = 0.40
    liquidity: float = 0.25
    size: float = 0.20
    dilution: float = 0.15


DEFAULT_WEIGHTS = ScoreWeights()


def token_score(
    f: TokenFeatures,
    w: ScoreWeights = DEFAULT_WEIGHTS,
    *,
    unlock_event: UnlockEvent | None = None,
    ut: UnlockThresholds = DEFAULT_UNLOCK,
) -> float:
    """Quality-adjusted attention score in [0, 1]. Higher = more notable. The
    dilution term is the inverse of unlock risk, so a heavy overhang or an
    imminent unlock drags the score down."""
    momentum = _clamp((f.price_change_24h / 0.20 + 1) / 2)  # -20%..+20% -> 0..1
    liquidity = _clamp(liquidity_ratio(f) / 0.20)  # 0..20%+ -> 0..1
    size = _clamp(math.log10(max(f.market_cap, 1.0)) / 10.0)  # ~$1..$10B -> 0..1 (log)
    dilution = 1.0 - unlock_risk(f, unlock_event=unlock_event, t=ut)
    score = w.momentum * momentum + w.liquidity * liquidity + w.size * size + w.dilution * dilution
    return round(score, 4)
