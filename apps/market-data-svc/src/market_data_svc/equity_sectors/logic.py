"""Pure sector- and company-level measurement. No I/O, stdlib only.

What this layer is for, and what it deliberately is not:

It measures **what has already happened** — relative strength, trend, breadth,
dispersion, how extended a name is, whether volume confirms it. It does not
forecast. The forecast is the AI layer's job, and it is required to reason
against these numbers rather than restate them; a measured layer that quietly
extrapolated would leave nothing to check the judgement against.

Two decisions carry the design:

**Everything is relative.** A sector up 4% in a market up 6% is a laggard, and
a company up 4% in a sector up 12% is a laggard twice over. Absolute returns are
reported because a reader wants them, but every score is built on the spread
against the benchmark or against the company's own sector — that is what
rotation actually means.

**Breadth is only computed where a population exists.** The eleven GICS sectors
partition the market, so "what share of its members are above their 50-day" is a
real measurement. A theme ETF's holdings are a manager's selection, so the same
number would be a statement about the manager, and it is left absent instead.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

#: Trading sessions per window. Approximations of calendar months, which is what
#: everyone means by "3-month momentum" — precision here would be false.
SESSIONS_1M = 21
SESSIONS_3M = 63
SESSIONS_6M = 126
SESSIONS_12M = 252
MA_FAST = 50
MA_SLOW = 200
#: Sessions of volume history the surge is measured against.
VOLUME_WINDOW = 20
#: Minimum sessions before a series is scored at all. Below this the windows
#: overlap the whole history and every number is the same number.
MIN_SESSIONS = 70


@dataclass(frozen=True)
class Component:
    """One piece of evidence: a signed contribution in [-1, 1] plus why."""

    key: str
    value: float
    note: str

    @property
    def rounded(self) -> float:
        return round(self.value, 4)


@dataclass(frozen=True)
class SectorRead:
    """One sector's or theme's measured state."""

    key: str
    etf: str
    label: str
    is_theme: bool
    last_close: float
    returns: dict[str, float | None]
    #: Return minus the benchmark's over the same window, in percentage points.
    relative: dict[str, float | None]
    #: Share of the sector's own members above their 50-day. None for themes.
    breadth: float | None
    #: p75 - p25 of member 3-month returns. None for themes.
    dispersion: float | None
    above_fast_ma: bool | None
    above_slow_ma: bool | None
    #: Whether relative strength is improving: 1m relative minus 3m relative.
    acceleration: float | None
    score: float
    components: tuple[Component, ...]
    members: int = 0
    notes: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class CompanyRead:
    """One company's measured state inside its sector."""

    symbol: str
    name: str | None
    sector: str | None
    industry: str | None
    market_cap: float | None
    last_close: float
    returns: dict[str, float | None]
    #: Return minus its OWN sector ETF's over the same window.
    relative_to_sector: dict[str, float | None]
    distance_to_52w_high_pct: float | None
    above_fast_ma: bool | None
    above_slow_ma: bool | None
    volume_surge: float | None
    adv_usd: float | None
    days_to_cover: float | None
    short_interest_chg_pct: float | None
    score: float
    components: tuple[Component, ...]


def _clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def soft(value: float) -> float:
    """Bound a ratio into (-1, 1) without a cliff.

    A hard clamp destroys information exactly where the ranking needs it most:
    a company +20pp against its sector and one +60pp both pinned at the same
    contribution, so the two became indistinguishable before the weights were
    even applied. tanh keeps every magnitude ordered while still bounding the
    term, which is the property the clamp was there for.
    """
    return math.tanh(value)


def squash(total: float) -> float:
    """Map a signed evidence total into (0, 1) without ever reaching the ends.

    A hard clamp was tried first and produced exactly the failure this function
    exists to avoid: 115 of 801 companies pinned at 1.000, including 37 of the 75
    in health care, which left the ranking with no resolution at the top — the
    only place anyone reads it. tanh is monotonic, so ordering is preserved
    everywhere, and it keeps separating totals long after a clamp would have
    given up: 2.0 and 3.0 map to 0.964 and 0.995 rather than both to 1.0.

    0.5 still means "no net evidence", which is what makes the number readable.
    """
    return 0.5 + 0.5 * math.tanh(total)


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = q * (len(ordered) - 1)
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] * (1.0 - (pos - low)) + ordered[high] * (pos - low)


def window_return_pct(closes: list[float], sessions: int) -> float | None:
    """Percentage change over the trailing ``sessions`` bars, or None."""
    if len(closes) <= sessions:
        return None
    prior = closes[-(sessions + 1)]
    if prior <= 0:
        return None
    return (closes[-1] / prior - 1.0) * 100.0


def moving_average(closes: list[float], window: int) -> float | None:
    if len(closes) < window:
        return None
    return sum(closes[-window:]) / window


def distance_to_high_pct(closes: list[float], sessions: int = SESSIONS_12M) -> float | None:
    """How far below the trailing high the last close sits, in percent.

    Positive means below the high. Zero means the name IS the high, which is a
    different statement from "close to it" and the two must not blur.
    """
    window = closes[-sessions:]
    if len(window) < 2:
        return None
    high = max(window)
    if high <= 0:
        return None
    return (1.0 - window[-1] / high) * 100.0


def volume_surge(volumes: list[float], window: int = VOLUME_WINDOW) -> float | None:
    """Latest volume over its trailing MEDIAN.

    Median, not mean: one prior spike drags a mean far enough that the next
    genuine surge reads as ordinary, and catching the genuine one is the point.
    """
    if len(volumes) < 3:
        return None
    baseline = _median(volumes[-(window + 1) : -1])
    if not baseline or baseline <= 0:
        return None
    return volumes[-1] / baseline


def _relative(returns: dict[str, float | None], benchmark: dict[str, float | None]) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for key, value in returns.items():
        base = benchmark.get(key)
        out[key] = None if (value is None or base is None) else round(value - base, 4)
    return out


def compute_returns(closes: list[float]) -> dict[str, float | None]:
    windows = {"1m": SESSIONS_1M, "3m": SESSIONS_3M, "6m": SESSIONS_6M, "12m": SESSIONS_12M}
    return {name: window_return_pct(closes, sessions) for name, sessions in windows.items()}


def sector_score(
    relative: dict[str, float | None],
    *,
    acceleration: float | None,
    breadth: float | None,
    above_fast: bool | None,
) -> tuple[float, tuple[Component, ...]]:
    """Ordering device for rotation. Not a probability, not a forecast.

    Weighted toward the medium window on purpose: one month of relative strength
    is as often noise as it is rotation, and twelve months is a description of
    the past rather than of what is currently happening.
    """
    components: list[Component] = []

    for window, weight, scale in (("1m", 0.25, 6.0), ("3m", 0.40, 12.0), ("6m", 0.20, 20.0)):
        value = relative.get(window)
        if value is None:
            continue
        components.append(
            Component(
                f"relative_{window}",
                soft(value / scale) * weight,
                f"{value:+.1f}pp vs the benchmark over {window}",
            )
        )

    if acceleration is not None:
        components.append(
            Component(
                "acceleration",
                soft(acceleration / 8.0) * 0.20,
                (
                    f"relative strength {'improving' if acceleration >= 0 else 'deteriorating'} "
                    f"({acceleration:+.1f}pp, 1m vs 3m)"
                ),
            )
        )

    if breadth is not None:
        # Centred on half the members participating: a rally carried by two
        # names is a different animal from one the whole sector is in.
        components.append(
            Component("breadth", _clamp((breadth - 0.5) * 2.0) * 0.15, f"{breadth:.0%} of members above their 50-day")
        )

    if above_fast is not None:
        components.append(
            Component(
                "trend",
                (0.10 if above_fast else -0.10),
                "above its own 50-day" if above_fast else "below its own 50-day",
            )
        )

    # 0.5 is "moving with the market", which is the honest midpoint for a
    # relative measure; the squash keeps strong readings distinguishable from
    # each other instead of collapsing them onto the ceiling.
    return round(squash(sum(c.value for c in components)), 4), tuple(components)


def company_score(
    relative_to_sector: dict[str, float | None],
    *,
    distance_to_high: float | None,
    volume_surge_ratio: float | None,
    above_fast: bool | None,
    days_to_cover: float | None,
) -> tuple[float, tuple[Component, ...]]:
    """Ordering device for "who is leading inside this sector".

    Leadership against the sector's own ETF is the spine of it. The extension
    term is deliberately non-monotonic: a name 40% below its high is not a
    leader, and one AT its high has less room than one just under it, so the
    contribution peaks in between rather than rewarding either extreme.
    """
    components: list[Component] = []

    for window, weight, scale in (("1m", 0.25, 8.0), ("3m", 0.35, 15.0), ("6m", 0.15, 25.0)):
        value = relative_to_sector.get(window)
        if value is None:
            continue
        components.append(
            Component(
                f"vs_sector_{window}",
                soft(value / scale) * weight,
                f"{value:+.1f}pp vs its sector over {window}",
            )
        )

    if distance_to_high is not None:
        proximity = _clamp(1.0 - abs(distance_to_high - 8.0) / 18.0, low=-1.0)
        components.append(
            Component(
                "position_vs_high",
                proximity * 0.15,
                f"{distance_to_high:.1f}% below its 52-week high",
            )
        )

    if volume_surge_ratio is not None and volume_surge_ratio > 0:
        components.append(
            Component(
                "volume_confirmation",
                soft(math.log(volume_surge_ratio) / math.log(3.0)) * 0.15,
                f"volume {volume_surge_ratio:.1f}x its trailing median",
            )
        )

    if above_fast is not None:
        components.append(
            Component("trend", 0.10 if above_fast else -0.10, "above its 50-day" if above_fast else "below its 50-day")
        )

    if days_to_cover is not None and days_to_cover > 0:
        # Short interest is fuel, not a thesis: it can only add, and only a
        # little. A heavily shorted laggard is still a laggard.
        components.append(
            Component(
                "short_fuel",
                max(0.0, soft(days_to_cover / 12.0)) * 0.10,
                f"{days_to_cover:.1f} days of volume to cover the short position",
            )
        )

    return round(squash(sum(c.value for c in components)), 4), tuple(components)


def breadth_and_dispersion(member_closes: list[list[float]]) -> tuple[float | None, float | None]:
    """Share of members above their 50-day, and the p75-p25 of their 3m returns.

    Returns (None, None) when too few members have enough history — a breadth
    number computed over three survivors says nothing about a sector of ninety.
    """
    above: list[bool] = []
    quarterly: list[float] = []
    for closes in member_closes:
        if len(closes) < MIN_SESSIONS:
            continue
        ma = moving_average(closes, MA_FAST)
        if ma is not None and ma > 0:
            above.append(closes[-1] > ma)
        ret = window_return_pct(closes, SESSIONS_3M)
        if ret is not None:
            quarterly.append(ret)
    if len(above) < 5:
        return None, None
    breadth = sum(1 for value in above if value) / len(above)
    p75, p25 = _quantile(quarterly, 0.75), _quantile(quarterly, 0.25)
    dispersion = None if (p75 is None or p25 is None) else round(p75 - p25, 2)
    return round(breadth, 4), dispersion
