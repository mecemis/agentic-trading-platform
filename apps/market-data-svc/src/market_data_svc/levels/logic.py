"""Pure level/zone/pivot/bias computations — no I/O, fully unit-testable.

Levels come from fractal swing points over a bounded candle window,
clustered within an ATR-based tolerance so repeated tests of the same
area merge into one level whose strength reflects touch count and
recency. Zones widen the strongest levels by a fraction of ATR into
accumulation (support) / distribution (resistance) bands. Pivots are
classic floor pivots from the prior completed UTC day (intraday charts)
or ISO week (daily charts), computed from 1h source candles so every
chart interval sees the same pivot prices. Bias blends EMA alignment,
swing structure (HH/HL vs LH/LL) and RSI into a bounded score.

All functions are stdlib-only and operate on ``CandleRow`` sequences
from ``candle_query`` (floats, ascending open_time).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from market_data_svc.candle_query import CandleRow

#: Below this many candles swing statistics are noise, not structure.
MIN_CANDLES = 60
#: Bars on each side that must not exceed a fractal swing high/low.
SWING_WING = 3
ATR_PERIOD = 14
RSI_PERIOD = 14
EMA_FAST = 20
EMA_SLOW = 50
#: Half-width of a zone band around its level, as a fraction of ATR.
ZONE_ATR_FRACTION = 0.25
#: Swings closer than this fraction of ATR merge into one level.
CLUSTER_ATR_FRACTION = 0.25
#: Cluster tolerance floor as a fraction of price (guards tiny-ATR regimes).
CLUSTER_MIN_PCT = 0.001
MAX_LEVELS = 8
ZONE_COUNT = 3
#: Touches inside the trailing quarter of the window earn a recency bonus.
RECENCY_WINDOW_FRACTION = 0.25
_RECENCY_BONUS = 1.0
_BIAS_THRESHOLD = 0.2

LevelKind = Literal["support", "resistance"]
ZoneKind = Literal["accumulation", "distribution"]
BiasDirection = Literal["up", "down", "neutral"]


class LevelsComputationError(ValueError):
    """Not enough data to compute levels (maps to HTTP 422)."""


@dataclass(frozen=True)
class Swing:
    """One fractal swing point."""

    index: int
    time: datetime
    price: float
    kind: Literal["high", "low"]


@dataclass(frozen=True)
class Level:
    """One clustered horizontal level."""

    price: float
    kind: LevelKind
    strength: float
    touches: int
    first_touch: datetime
    last_touch: datetime


@dataclass(frozen=True)
class Zone:
    """A level widened into a band by a fraction of ATR."""

    kind: ZoneKind
    low: float
    high: float
    level_price: float


@dataclass(frozen=True)
class PivotSet:
    """Classic floor pivots from the prior completed period."""

    period: Literal["day", "week"]
    period_start: datetime
    pp: float
    r1: float
    r2: float
    r3: float
    s1: float
    s2: float
    s3: float


@dataclass(frozen=True)
class Bias:
    """Deterministic trend read over the analyzed window."""

    direction: BiasDirection
    score: float
    notes: tuple[str, ...]


@dataclass(frozen=True)
class LevelsResult:
    """Everything the levels endpoint serves for one (symbol, interval)."""

    last_close: float
    atr: float
    levels: tuple[Level, ...]
    zones: tuple[Zone, ...]
    pivots: PivotSet | None
    bias: Bias


def wilder_atr(candles: list[CandleRow], period: int = ATR_PERIOD) -> float | None:
    """Wilder-smoothed average true range of the final bar; None if short."""
    if len(candles) < period + 1:
        return None
    true_ranges: list[float] = []
    for prev, cur in zip(candles, candles[1:], strict=False):
        true_ranges.append(max(cur.high - cur.low, abs(cur.high - prev.close), abs(cur.low - prev.close)))
    atr = sum(true_ranges[:period]) / period
    for tr in true_ranges[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def ema_last(values: list[float], period: int) -> float | None:
    """Final EMA value (SMA-seeded); None if fewer than ``period`` values."""
    if len(values) < period:
        return None
    ema = sum(values[:period]) / period
    k = 2.0 / (period + 1)
    for value in values[period:]:
        ema = value * k + ema * (1.0 - k)
    return ema


def wilder_rsi(values: list[float], period: int = RSI_PERIOD) -> float | None:
    """Wilder RSI of the final value; None if insufficient history."""
    if len(values) < period + 1:
        return None
    gains: list[float] = []
    losses: list[float] = []
    for prev, cur in zip(values, values[1:], strict=False):
        delta = cur - prev
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:], strict=True):
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0.0:
        # No losses: flat series is neutral, pure gains are max-overbought.
        return 50.0 if avg_gain == 0.0 else 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def find_swings(candles: list[CandleRow], wing: int = SWING_WING) -> list[Swing]:
    """Fractal swing highs/lows: a bar whose wing on each side never beats it.

    Plateaus resolve to their first bar (strict ``>``/``<`` against the
    left wing, ``>=``/``<=`` against the right) so a flat top yields one
    swing, not ``wing`` of them.
    """
    swings: list[Swing] = []
    for i in range(wing, len(candles) - wing):
        high = candles[i].high
        low = candles[i].low
        left = candles[i - wing : i]
        right = candles[i + 1 : i + 1 + wing]
        if all(high > c.high for c in left) and all(high >= c.high for c in right):
            swings.append(Swing(index=i, time=candles[i].open_time, price=high, kind="high"))
        if all(low < c.low for c in left) and all(low <= c.low for c in right):
            swings.append(Swing(index=i, time=candles[i].open_time, price=low, kind="low"))
    return swings


def cluster_levels(
    swings: list[Swing],
    *,
    tolerance: float,
    last_close: float,
    recency_cutoff: datetime,
    max_levels: int = MAX_LEVELS,
) -> list[Level]:
    """Merge price-adjacent swings into levels ranked by touches + recency.

    Greedy single pass over price-sorted swings: a swing joins the open
    cluster while it stays within ``tolerance`` of the cluster's running
    mean, otherwise it starts a new one. Returned levels are the strongest
    ``max_levels``, sorted by price descending for stable output.
    """
    if not swings:
        return []

    ordered = sorted(swings, key=lambda s: s.price)
    clusters: list[list[Swing]] = [[ordered[0]]]
    for swing in ordered[1:]:
        current = clusters[-1]
        mean = sum(s.price for s in current) / len(current)
        if swing.price - mean <= tolerance:
            current.append(swing)
        else:
            clusters.append([swing])

    levels: list[Level] = []
    for cluster in clusters:
        price = sum(s.price for s in cluster) / len(cluster)
        touches = len(cluster)
        first_touch = min(s.time for s in cluster)
        last_touch = max(s.time for s in cluster)
        strength = float(touches) + (_RECENCY_BONUS if last_touch >= recency_cutoff else 0.0)
        kind: LevelKind = "support" if price <= last_close else "resistance"
        levels.append(
            Level(
                price=price,
                kind=kind,
                strength=strength,
                touches=touches,
                first_touch=first_touch,
                last_touch=last_touch,
            )
        )

    levels.sort(key=lambda level: level.strength, reverse=True)
    strongest = levels[:max_levels]
    strongest.sort(key=lambda level: level.price, reverse=True)
    return strongest


def build_zones(levels: list[Level], *, atr: float, zone_count: int = ZONE_COUNT) -> list[Zone]:
    """Widen the strongest supports/resistances into ±ATR-fraction bands."""
    half_width = atr * ZONE_ATR_FRACTION
    zones: list[Zone] = []
    kind_pairs: tuple[tuple[LevelKind, ZoneKind], ...] = (
        ("support", "accumulation"),
        ("resistance", "distribution"),
    )
    for level_kind, zone_kind in kind_pairs:
        matching = [level for level in levels if level.kind == level_kind]
        matching.sort(key=lambda level: level.strength, reverse=True)
        for level in matching[:zone_count]:
            zones.append(
                Zone(
                    kind=zone_kind,
                    low=level.price - half_width,
                    high=level.price + half_width,
                    level_price=level.price,
                )
            )
    zones.sort(key=lambda zone: zone.level_price, reverse=True)
    return zones


def _period_start(moment: datetime, *, weekly: bool) -> datetime:
    day_start = datetime(moment.year, moment.month, moment.day, tzinfo=UTC)
    if not weekly:
        return day_start
    return day_start - timedelta(days=day_start.weekday())


def compute_pivots(hour_candles: list[CandleRow], *, weekly: bool) -> PivotSet | None:
    """Floor pivots (PP, R1–R3, S1–S3) from the prior completed period.

    Requires the source data to start *before* the prior period so the
    prior period's extremes are trustworthy; otherwise returns None
    (short backfills must not produce misleading pivot prices).
    """
    if not hour_candles:
        return None
    duration = timedelta(days=7) if weekly else timedelta(days=1)
    current_start = _period_start(hour_candles[-1].open_time.astimezone(UTC), weekly=weekly)
    prior_start = current_start - duration

    if hour_candles[0].open_time.astimezone(UTC) > prior_start:
        return None
    prior = [c for c in hour_candles if prior_start <= c.open_time.astimezone(UTC) < current_start]
    if not prior:
        return None

    high = max(c.high for c in prior)
    low = min(c.low for c in prior)
    close = prior[-1].close
    pp = (high + low + close) / 3.0
    return PivotSet(
        period="week" if weekly else "day",
        period_start=prior_start,
        pp=pp,
        r1=2.0 * pp - low,
        r2=pp + (high - low),
        r3=high + 2.0 * (pp - low),
        s1=2.0 * pp - high,
        s2=pp - (high - low),
        s3=low - 2.0 * (high - pp),
    )


def _structure_score(swings: list[Swing]) -> tuple[float, str | None]:
    highs = [s for s in swings if s.kind == "high"][-2:]
    lows = [s for s in swings if s.kind == "low"][-2:]
    if len(highs) < 2 or len(lows) < 2:
        return 0.0, None
    higher_highs = highs[1].price > highs[0].price
    higher_lows = lows[1].price > lows[0].price
    if higher_highs and higher_lows:
        return 0.3, "structure: higher highs and higher lows"
    if not higher_highs and not higher_lows:
        return -0.3, "structure: lower highs and lower lows"
    return 0.0, "structure: mixed"


def compute_bias(candles: list[CandleRow], swings: list[Swing]) -> Bias:
    """Blend EMA alignment, swing structure and RSI into a bounded score."""
    closes = [c.close for c in candles]
    last_close = closes[-1]
    notes: list[str] = []
    score = 0.0

    ema_fast = ema_last(closes, EMA_FAST)
    ema_slow = ema_last(closes, EMA_SLOW)
    if ema_fast is not None and ema_slow is not None:
        if ema_fast > ema_slow:
            score += 0.4 if last_close > ema_fast else 0.2
            notes.append(
                f"EMA{EMA_FAST} above EMA{EMA_SLOW}"
                + (" with price above" if last_close > ema_fast else " but price below")
                + f" EMA{EMA_FAST}"
            )
        elif ema_fast < ema_slow:
            score -= 0.4 if last_close < ema_fast else 0.2
            notes.append(
                f"EMA{EMA_FAST} below EMA{EMA_SLOW}"
                + (" with price below" if last_close < ema_fast else " but price above")
                + f" EMA{EMA_FAST}"
            )

    structure, structure_note = _structure_score(swings)
    score += structure
    if structure_note is not None:
        notes.append(structure_note)

    rsi = wilder_rsi(closes)
    if rsi is not None:
        rsi_component = max(-0.3, min(0.3, (rsi - 50.0) / 50.0 * 0.3))
        score += rsi_component
        notes.append(f"RSI{RSI_PERIOD} at {rsi:.1f}")

    direction: BiasDirection = "neutral"
    if score >= _BIAS_THRESHOLD:
        direction = "up"
    elif score <= -_BIAS_THRESHOLD:
        direction = "down"
    return Bias(direction=direction, score=round(score, 3), notes=tuple(notes))


def compute_levels(
    candles: list[CandleRow],
    *,
    pivot_candles: list[CandleRow],
    interval: str,
    max_levels: int = MAX_LEVELS,
    zone_count: int = ZONE_COUNT,
) -> LevelsResult:
    """Full levels/zones/pivots/bias read over one candle window.

    ``candles`` drive swings, clustering, zones and bias at the chart
    interval; ``pivot_candles`` are 1h rows so pivots stay identical
    across chart intervals. Raises :class:`LevelsComputationError` when
    the window is too short to be structural.
    """
    if len(candles) < MIN_CANDLES:
        raise LevelsComputationError(f"need at least {MIN_CANDLES} candles, got {len(candles)}")

    last_close = candles[-1].close
    atr = wilder_atr(candles)
    if atr is None or atr <= 0.0:
        raise LevelsComputationError("ATR unavailable — candle window too short or degenerate")

    swings = find_swings(candles)
    tolerance = max(atr * CLUSTER_ATR_FRACTION, last_close * CLUSTER_MIN_PCT)
    window_span = candles[-1].open_time - candles[0].open_time
    recency_cutoff = candles[-1].open_time - window_span * RECENCY_WINDOW_FRACTION
    levels = cluster_levels(
        swings,
        tolerance=tolerance,
        last_close=last_close,
        recency_cutoff=recency_cutoff,
        max_levels=max_levels,
    )
    zones = build_zones(levels, atr=atr, zone_count=zone_count)
    pivots = compute_pivots(pivot_candles, weekly=interval == "1d")
    bias = compute_bias(candles, swings)

    return LevelsResult(
        last_close=last_close,
        atr=atr,
        levels=tuple(levels),
        zones=tuple(zones),
        pivots=pivots,
        bias=bias,
    )
