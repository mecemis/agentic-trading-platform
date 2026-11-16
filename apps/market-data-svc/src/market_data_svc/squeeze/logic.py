"""Pure squeeze feature extraction, liquidation-cluster modelling and scoring.

No I/O, stdlib-only, fully unit-testable. Everything here operates on plain
sequences handed over by ``repository``.

Three ideas carry the design:

**1. Decomposed evidence, never a bare number.** Every component contributes a
signed contribution *and* a human-readable note, so the surface can always show
*why* a symbol ranks where it does. This is not a stylistic choice — it is the
posture the derivatives-positioning spec (§6) authorised: "advisory, decomposed
evidence-vector — no black-box score". A single opaque 0-100 would be exactly
the thing that was refused.

**2. Symmetry.** A short squeeze and a long flush are the same mechanic with the
sign flipped: crowded positioning on one side, a cost that bleeds it, a trigger
level nearby, and fuel above/below in the form of stops and liquidations. One
set of features serves both by orienting each component against ``direction``.

**3. Crowding is not the same as pressure.** Crowded shorts alone predict
nothing (that is the L/S-extremes result). The evidence only becomes interesting
where crowding coincides with *cost* (negative funding bleeding the shorts),
*proximity* (price sitting under a level), and *fuel* (liquidation mass
overhead). The heuristic weights encode that: no single block can carry a
symbol to the top of the ranking on its own.

The heuristic score is an **ordering device**, not a probability. When a
calibrated artifact exists, ``model`` converts the same feature vector into a
probability with a measured base rate; when it does not, the API says
``calibrated: false`` and the score orders without claiming a likelihood.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from market_data_svc.candle_query import CandleRow

#: Below this many hourly candles the trailing statistics are noise.
MIN_CANDLES = 120
#: Trailing window for causal z-scores and percentiles (30 days of 1h bars).
TRAILING_WINDOW = 720
ATR_PERIOD = 14
#: Bollinger window used for the compression measure.
BB_PERIOD = 20
#: Hours of look-back for the "recent high/low" trigger distance.
RECENT_EXTREME_LOOKBACK = 480

#: Leverage buckets and their assumed share of new open interest. Binance does
#: not publish the true leverage distribution — nobody does — so this is an
#: assumption, weighted toward the retail-heavy middle. Every number derived
#: from it is tagged ``assumption_based`` all the way to the UI.
LEVERAGE_BUCKETS: tuple[tuple[int, float], ...] = (
    (5, 0.15),
    (10, 0.30),
    (25, 0.30),
    (50, 0.17),
    (100, 0.08),
)
#: Maintenance-margin rate assumed across buckets. Real tiers vary by notional;
#: this is the common retail tier and moves the modelled liquidation price by
#: well under the width of a price bucket.
MAINTENANCE_MARGIN_RATE = 0.005
#: Distances above/below spot at which modelled liquidation mass is reported.
FUEL_BANDS_PCT: tuple[float, ...] = (2.0, 5.0, 10.0)
#: How far back open-interest growth is attributed as still-live positions.
#: Bounded for two reasons. Substantively: a position opened a month ago at a
#: price far from spot has almost certainly been closed, liquidated, or had
#: margin added, so counting it as fuel overstates the pile. Numerically:
#: accumulating a month of OI *increases* and dividing by the *current* OI
#: compares a flow to a stock, which saturates the ratio for nearly every
#: symbol and destroys the component's ability to discriminate.
FUEL_ATTRIBUTION_HOURS = 168

#: Realised liquidation notional below this share of open interest is noise.
_MIN_MEANINGFUL_LIQ_RATIO = 0.0005

# --- LOCKED squeeze-event label (brief §3) ----------------------------------
# These live here, not in the research script, because the label has TWO
# consumers — the offline calibration study and the live outcome worker that
# scores production forecasts — and two copies of a definition drift. If they
# drifted, the live Brier score would silently be measuring a different event
# than the model was fitted on, and the drift monitor would become the thing
# that needs monitoring.
#
# Changing any of these invalidates the pre-registration and needs a new brief.
LABEL_K_ATR = 2.0
LABEL_MIN_MOVE_PCT = 5.0
LABEL_OI_DROP_PCT = 3.0

# --- tape: how much of the qualifying move has already happened -------------
# The scan answers "is a forced-closure event likely". It has never answered
# "has it already started", and those are different questions with opposite
# consequences: a setup whose move is 90% spent is not a better version of the
# same setup, it is a worse one. The tape measures the second question with the
# SAME arithmetic the event label uses, run backwards over the trailing window,
# so the two can never mean different things.
#
#: Bars between the anchor close and now. 24 hourly bars is one day, which is
#: also the primary forecast horizon — so "the move already happened" is
#: measured over exactly the window the 24h probability is talking about.
TAPE_ANCHOR_BARS = 24
#: Trailing bars the current bar's volume is compared against.
TAPE_VOLUME_WINDOW = 20
#: Bucket edges on ``progress`` (excursion ÷ qualifying threshold).
_TAPE_STARTING = 0.25
_TAPE_UNDERWAY = 0.60
#: Below this share of the excursion retained at the last close, a move that
#: cleared the threshold is called faded rather than fired: the spike happened
#: and gave itself back, which is the opposite of a squeeze in progress.
_TAPE_RETENTION_FLOOR = 0.4

#: Score bands. Deliberately coarse — the underlying evidence does not support
#: finer discrimination, and a 0-100 gauge would imply precision we do not have.
_BAND_THRESHOLDS: tuple[tuple[float, str], ...] = (
    (0.75, "extreme"),
    (0.55, "elevated"),
    (0.35, "building"),
    (0.0, "quiet"),
)

Direction = Literal["short", "long"]
Band = Literal["extreme", "elevated", "building", "quiet"]
#: Where the trailing window says the move already is. Measured, not judged —
#: the AI layer is shown this and may argue with it, but the table renders it.
MoveStatus = Literal["not_started", "starting", "underway", "fired", "faded"]

#: What the two forecast horizons actually claim, echoed in every API response.
#: The event definition is deliberately narrower than "price went up": without
#: the open-interest condition the label degenerates into "was there a rally",
#: which prior research already answered and killed.
HORIZONS_DOC: dict[str, str] = {
    "24": "P(a forced-covering event within 24h): max move >= max(2x ATR%, 5%) AND open interest falls >= 3% from its in-window peak",
    "72": "Same event definition over 72h",
}


class SqueezeComputationError(ValueError):
    """Not enough data to compute a squeeze read (maps to HTTP 422)."""


@dataclass(frozen=True)
class OpenInterestPoint:
    """One open-interest / positioning observation."""

    ts: datetime
    #: None where the poll wrote positioning but no open interest. Deliberately
    #: nullable rather than zero-filled: every consumer below has to decide what
    #: a gap means, and the one place that silently treated it as a real zero
    #: produced a -100% change and a 4.3x fuel figure out of nothing.
    oi_base: float | None
    oi_usd: float | None
    circulating_supply: float | None = None
    toptrader_ls_position: float | None = None
    global_ls_account: float | None = None
    taker_ls_vol_ratio: float | None = None


@dataclass(frozen=True)
class FundingPoint:
    """One realised funding payment."""

    ts: datetime
    rate: float


@dataclass(frozen=True)
class LiquidationTotals:
    """Realised liquidation notional over a window, split by dead position."""

    short_usd: float = 0.0
    long_usd: float = 0.0


@dataclass(frozen=True)
class Component:
    """One piece of evidence: a signed contribution plus why."""

    key: str
    #: Contribution in [-1, 1] BEFORE the block weight is applied.
    value: float
    note: str

    @property
    def rounded(self) -> float:
        return round(self.value, 4)


@dataclass(frozen=True)
class FuelLadder:
    """Forced-closure notional sitting within reach, laddered.

    ``unit`` says what the bands measure, because the two markets answer the
    same question with different axes: a crypto short dies at a PRICE (distance
    from spot), an equity short has no liquidation price and is instead bounded
    by TIME (days of average volume needed to buy it back). Rendering one as the
    other would silently relabel the axis.
    """

    assumption_based: bool
    bands_pct: tuple[float, ...]
    notional_usd: tuple[float, ...]
    unit: str = "price_pct"


@dataclass(frozen=True)
class Tape:
    """How much of the qualifying move has already happened, and on what volume.

    Every field is measured. ``status`` in particular is arithmetic on
    ``progress``, not an opinion — it exists so the operator (and the AI layer)
    read the same bucket rather than each inventing one from the percentages.
    """

    #: Directional travel from the anchor close to the window's extreme, %.
    excursion_pct: float | None
    #: Directional travel from the anchor close to the LAST close, %. A spike
    #: that fully retraced has a large excursion and a small retained move.
    retained_pct: float | None
    #: The move that would qualify as an event here: max(2 x ATR%, 5%).
    threshold_pct: float | None
    #: ``excursion_pct / threshold_pct``. 1.0 means the move already qualified.
    progress: float | None
    status: MoveStatus
    #: Latest bar's volume over the trailing median. 1.0 is an ordinary bar.
    volume_ratio: float | None
    volume_z: float | None
    anchor_bars: int
    #: The close the excursion is measured FROM. Carried as a price, not only as
    #: the percentages above, because the level plan needs somewhere to put an
    #: invalidation and a percentage cannot be drawn on a chart.
    anchor_price: float | None = None
    #: The window's extreme AGAINST the direction — the 24-bar low for a short
    #: squeeze, the 24-bar high for a long flush. This is the structural level
    #: that says the coil is gone: price making a new low over the same window
    #: the excursion is measured on has undone the setup being scored.
    invalidation_price: float | None = None


@dataclass(frozen=True)
class SqueezeRead:
    """Full decomposed read for one symbol and direction."""

    direction: Direction
    score: float
    band: Band
    components: tuple[Component, ...]
    features: dict[str, float | None]
    fuel: FuelLadder
    last_close: float
    notes: tuple[str, ...]
    tape: Tape


# --- small numeric helpers --------------------------------------------------


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _stdev(values: list[float], mean: float) -> float:
    if len(values) < 2:
        return 0.0
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


def causal_zscore(series: list[float]) -> float | None:
    """Z-score of the last point against everything strictly before it.

    Excluding the current point from its own mean/σ is what makes this usable
    at decision time; including it shrinks extremes toward zero exactly when
    they matter and is a classic quiet look-ahead.
    """
    if len(series) < 3:
        return None
    history, current = series[:-1], series[-1]
    mean = _mean(history)
    sd = _stdev(history, mean)
    if sd <= 0.0:
        return None
    return (current - mean) / sd


def causal_percentile(series: list[float]) -> float | None:
    """Fraction of prior observations the last point exceeds, in [0, 1]."""
    if len(series) < 3:
        return None
    history, current = series[:-1], series[-1]
    below = sum(1 for v in history if v < current)
    return below / len(history)


def wilder_atr(candles: list[CandleRow], period: int = ATR_PERIOD) -> float | None:
    """Wilder's ATR over the trailing window. None when the window is short."""
    if len(candles) <= period:
        return None
    trs: list[float] = []
    for prev, cur in zip(candles, candles[1:], strict=False):
        trs.append(max(cur.high - cur.low, abs(cur.high - prev.close), abs(cur.low - prev.close)))
    atr = _mean(trs[:period])
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def realized_vol_pct(candles: list[CandleRow], window: int) -> float | None:
    """Annualised realised vol (%) from hourly log returns over ``window`` bars."""
    closes = [c.close for c in candles[-(window + 1) :] if c.close > 0]
    if len(closes) < 3:
        return None
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:], strict=False)]
    mean = _mean(rets)
    sd = _stdev(rets, mean)
    return sd * math.sqrt(24 * 365) * 100.0


def bollinger_width_pct(candles: list[CandleRow], period: int = BB_PERIOD) -> float | None:
    """Bollinger band width as a percentage of the mean close."""
    closes = [c.close for c in candles[-period:]]
    if len(closes) < period:
        return None
    mean = _mean(closes)
    if mean <= 0.0:
        return None
    return (4.0 * _stdev(closes, mean)) / mean * 100.0


def _clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _oriented(value: float, direction: Direction) -> float:
    """Flip a short-oriented quantity for the long-flush read."""
    return value if direction == "short" else -value


# --- modelled liquidation clusters ------------------------------------------


def model_liquidation_fuel(
    oi_points: list[OpenInterestPoint],
    candles: list[CandleRow],
    *,
    direction: Direction,
    bands_pct: tuple[float, ...] = FUEL_BANDS_PCT,
    attribution_hours: int = FUEL_ATTRIBUTION_HOURS,
) -> FuelLadder:
    """Estimate liquidation notional between spot and each band.

    Method (the published heatmap approach, simplified and stated honestly):
    each *increase* in open interest is treated as new positions opened inside
    that bar's price range; the increment is split across assumed leverage
    buckets; each bucket's liquidation price follows
    ``P_liq = P * (1 ± 1/L ∓ mmr)``; and the notional is accumulated into the
    band it falls in.

    For the short read only positions that die on the way *up* count, and vice
    versa. Positions whose modelled liquidation price is already behind spot are
    dropped: they have either been liquidated or moved their margin, and either
    way they are not fuel any more.

    Only the trailing ``attribution_hours`` of open-interest growth is counted;
    see ``FUEL_ATTRIBUTION_HOURS`` for why an unbounded window both overstates
    and de-discriminates.

    This is a model resting on an unobservable — the true leverage mix — so the
    result carries ``assumption_based=True`` for the whole way to the UI. It is
    a feature input, never a headline number.
    """
    by_ts = {c.open_time: c for c in candles}
    spot = candles[-1].close if candles else 0.0
    totals = [0.0 for _ in bands_pct]
    if spot <= 0.0 or len(oi_points) < 2:
        return FuelLadder(assumption_based=True, bands_pct=bands_pct, notional_usd=tuple(totals))

    recent = oi_points[-(attribution_hours + 1) :]
    for prev, cur in zip(recent, recent[1:], strict=False):
        # A gap on either side breaks the pair, and skipping is the only honest
        # answer: treating the gap as zero made the hour AFTER it look like the
        # whole book had just been opened, which inflated the ladder 4.3x on a
        # single missing row.
        if cur.oi_base is None or prev.oi_base is None:
            continue
        delta_base = cur.oi_base - prev.oi_base
        if delta_base <= 0.0:
            continue
        candle = by_ts.get(cur.ts)
        entry = (
            candle.close
            if candle is not None
            else (cur.oi_usd / cur.oi_base if cur.oi_usd is not None and cur.oi_base > 0 else 0.0)
        )
        if entry <= 0.0:
            continue
        notional = delta_base * entry

        for leverage, share in LEVERAGE_BUCKETS:
            if direction == "short":
                liq_price = entry * (1.0 + 1.0 / leverage - MAINTENANCE_MARGIN_RATE)
                if liq_price <= spot:
                    continue  # already blown through
                move_pct = (liq_price / spot - 1.0) * 100.0
            else:
                liq_price = entry * (1.0 - 1.0 / leverage + MAINTENANCE_MARGIN_RATE)
                if liq_price >= spot:
                    continue
                move_pct = (1.0 - liq_price / spot) * 100.0

            for index, band in enumerate(bands_pct):
                if move_pct <= band:
                    totals[index] += notional * share

    return FuelLadder(assumption_based=True, bands_pct=bands_pct, notional_usd=tuple(totals))


# --- evidence blocks --------------------------------------------------------


def _crowding_components(
    oi_points: list[OpenInterestPoint], *, direction: Direction
) -> tuple[list[Component], dict[str, float | None]]:
    """Block A — is the losing side crowded?"""
    components: list[Component] = []
    features: dict[str, float | None] = {}

    oi_series = [p.oi_usd for p in oi_points if p.oi_usd is not None and p.oi_usd > 0]
    oi_z = causal_zscore(oi_series) if len(oi_series) >= 3 else None
    features["oi_z"] = oi_z
    if oi_z is not None:
        # Elevated OI means more positions exist to be forced out. This is
        # capacity, not direction — it is weighted low and applies to both reads.
        contribution = _clamp(oi_z / 3.0) * 0.6
        components.append(Component("oi_z", contribution, f"open interest {oi_z:+.1f}σ vs its trailing 30d"))

    if len(oi_points) >= 25:
        old = oi_points[-25].oi_usd
        latest = oi_points[-1].oi_usd
        # Both endpoints required. Guarding only the denominator was the bug:
        # a missing NUMERATOR read as open interest having gone to zero, which
        # is a -100% change and the strongest negative this block can emit.
        if old is not None and old > 0 and latest is not None:
            chg_24h = (latest / old - 1.0) * 100.0
            features["oi_chg_24h_pct"] = chg_24h
            components.append(
                Component("oi_chg_24h", _clamp(chg_24h / 20.0) * 0.4, f"open interest {chg_24h:+.1f}% over 24h")
            )

    position_ratios = [p.toptrader_ls_position for p in oi_points if p.toptrader_ls_position is not None]
    if len(position_ratios) >= 3:
        latest = position_ratios[-1]
        features["toptrader_ls_position"] = latest
        pct = causal_percentile(position_ratios)
        features["toptrader_ls_position_pctile"] = pct
        if pct is not None:
            # Low long/short ratio = shorts crowded = fuel for a short squeeze.
            crowding = _oriented(1.0 - 2.0 * pct, direction)
            side = "shorts" if direction == "short" else "longs"
            components.append(
                Component(
                    "toptrader_position_crowding",
                    _clamp(crowding),
                    f"top-trader long/short positions at {latest:.2f} ({pct:.0%} percentile) — {side} crowded"
                    if crowding > 0
                    else f"top-trader long/short positions at {latest:.2f} ({pct:.0%} percentile) — {side} not crowded",
                )
            )

    account_ratios = [p.global_ls_account for p in oi_points if p.global_ls_account is not None]
    if len(account_ratios) >= 3:
        pct = causal_percentile(account_ratios)
        features["global_ls_account_pctile"] = pct
        if pct is not None:
            components.append(
                Component(
                    "global_account_crowding",
                    _clamp(_oriented(1.0 - 2.0 * pct, direction)) * 0.5,
                    f"retail long/short accounts at {pct:.0%} percentile",
                )
            )

    return components, features


def _funding_payer(annualized_pct: float) -> str:
    """Who is bleeding. Exactly zero is neither, and saying otherwise is a lie
    the operator would have to check against the venue to catch."""
    if annualized_pct < 0:
        return "shorts paying longs"
    if annualized_pct > 0:
        return "longs paying shorts"
    return "flat — neither side paying"


def _cost_components(
    funding: list[FundingPoint], *, direction: Direction
) -> tuple[list[Component], dict[str, float | None]]:
    """Block C — is the crowded side paying to stay there?

    Funding is the crypto analogue of a borrow fee. Positive funding means longs
    pay shorts; negative means shorts pay longs. A crowded side that is also
    *bleeding* is the setup; a crowded side collecting funding can sit forever.
    """
    components: list[Component] = []
    features: dict[str, float | None] = {}
    if not funding:
        return components, features

    rates = [f.rate for f in funding]
    latest = rates[-1]
    # 3 payments a day, 365 days.
    annualized = latest * 3 * 365 * 100.0
    features["funding_annualized_pct"] = annualized
    features["funding_rate"] = latest

    # For the short read, NEGATIVE funding is the bleed; for the long read it is
    # positive funding. ``_oriented`` handles the flip.
    bleed = _oriented(-annualized, direction)
    components.append(
        Component(
            "funding_cost",
            _clamp(bleed / 50.0),
            f"funding {annualized:+.1f}%/yr — " + _funding_payer(annualized),
        )
    )

    zscore = causal_zscore(rates)
    features["funding_z"] = zscore
    if zscore is not None:
        components.append(
            Component(
                "funding_z", _clamp(_oriented(-zscore, direction) / 3.0) * 0.5, f"funding {zscore:+.1f}σ vs trailing"
            )
        )

    streak = 0
    for rate in reversed(rates):
        if (rate < 0) if direction == "short" else (rate > 0):
            streak += 1
        else:
            break
    features["funding_bleed_streak"] = float(streak)
    if streak >= 3:
        components.append(
            Component(
                "funding_streak",
                _clamp(streak / 12.0) * 0.5,
                f"{streak} consecutive funding periods against the crowded side",
            )
        )

    return components, features


def _trigger_components(
    candles: list[CandleRow], *, direction: Direction, atr: float
) -> tuple[list[Component], dict[str, float | None]]:
    """Block D — is price sitting where a break would cascade?"""
    components: list[Component] = []
    features: dict[str, float | None] = {}
    last_close = candles[-1].close
    window = candles[-RECENT_EXTREME_LOOKBACK:]

    if direction == "short":
        extreme = max(c.high for c in window)
        distance = (extreme - last_close) / atr if atr > 0 else None
        label = "recent high"
    else:
        extreme = min(c.low for c in window)
        distance = (last_close - extreme) / atr if atr > 0 else None
        label = "recent low"

    features["distance_to_extreme_atr"] = distance
    # The level itself, not just how far away it is. The distance drives the
    # score; the price is what a chart (and a level plan) can actually use.
    features["trigger_price"] = extreme
    if distance is not None:
        # Closer is hotter; beyond ~4 ATR the level is not a near-term trigger.
        proximity = _clamp(1.0 - distance / 4.0, low=0.0)
        components.append(
            Component(
                "trigger_proximity",
                proximity,
                f"{distance:.1f} ATR from the {len(window)}h {label}",
            )
        )
    return components, features


def _flow_components(
    candles: list[CandleRow], taker_ratios: list[float], *, direction: Direction
) -> tuple[list[Component], dict[str, float | None]]:
    """Block E — is the crowded side pressing into a market that will not move?

    The interesting divergence is aggressive selling that fails to push price
    down (shorts leaning on a bid that absorbs them), and its mirror.
    """
    components: list[Component] = []
    features: dict[str, float | None] = {}
    if len(candles) < 25 or not taker_ratios:
        return components, features

    price_chg = (candles[-1].close / candles[-25].close - 1.0) * 100.0
    features["price_chg_24h_pct"] = price_chg
    latest_ratio = taker_ratios[-1]
    features["taker_ls_vol_ratio"] = latest_ratio

    # ratio < 1 means taker sell dominates.
    selling = latest_ratio < 1.0
    if direction == "short" and selling and price_chg >= 0:
        components.append(
            Component(
                "flow_divergence",
                _clamp(abs(price_chg) / 5.0) * 0.8,
                f"taker sell dominant ({latest_ratio:.2f}) while price is {price_chg:+.1f}% over 24h — absorption",
            )
        )
    elif direction == "long" and not selling and price_chg <= 0:
        components.append(
            Component(
                "flow_divergence",
                _clamp(abs(price_chg) / 5.0) * 0.8,
                f"taker buy dominant ({latest_ratio:.2f}) while price is {price_chg:+.1f}% over 24h — distribution",
            )
        )
    return components, features


def _volatility_components(candles: list[CandleRow], *, atr: float) -> tuple[list[Component], dict[str, float | None]]:
    """Block F — is the market coiled, and how violently would it move?"""
    components: list[Component] = []
    features: dict[str, float | None] = {}
    last_close = candles[-1].close

    rv = realized_vol_pct(candles, window=min(len(candles) - 1, TRAILING_WINDOW))
    features["realized_vol_pct"] = rv
    features["atr_pct"] = (atr / last_close * 100.0) if last_close > 0 else None

    widths = [
        w for w in (bollinger_width_pct(candles[: i + 1]) for i in range(BB_PERIOD, len(candles))) if w is not None
    ]
    if len(widths) >= 3:
        pct = causal_percentile(widths)
        features["bb_width_pctile"] = pct
        if pct is not None:
            # Compression precedes expansion: a low percentile is the coil.
            components.append(
                Component("compression", _clamp(1.0 - 2.0 * pct) * 0.6, f"Bollinger width at {pct:.0%} percentile")
            )
    return components, features


def _fuel_components(
    fuel: FuelLadder, realized: LiquidationTotals, *, direction: Direction, oi_usd: float | None
) -> tuple[list[Component], dict[str, float | None]]:
    """Block B — how much forced-closure mass is within reach?"""
    components: list[Component] = []
    features: dict[str, float | None] = {}

    near_fuel = fuel.notional_usd[1] if len(fuel.notional_usd) > 1 else 0.0
    features["modelled_fuel_5pct_usd"] = near_fuel
    if oi_usd is not None and oi_usd > 0:
        ratio = near_fuel / oi_usd
        features["modelled_fuel_5pct_over_oi"] = ratio
        components.append(
            Component(
                "modelled_fuel",
                _clamp(ratio * 4.0) * 0.8,
                f"modelled liquidation mass within 5% is {ratio:.0%} of open interest (assumption-based)",
            )
        )

    realized_usd = realized.short_usd if direction == "short" else realized.long_usd
    features["realized_liq_24h_usd"] = realized_usd
    if realized_usd > 0 and oi_usd is not None and oi_usd > 0:
        ratio = realized_usd / oi_usd
        # Below this the notional is a rounding artifact against open interest.
        # Emitting a zero-valued component that reads "cascade already running"
        # would put a confident sentence next to no evidence — worse than
        # staying quiet.
        if ratio >= _MIN_MEANINGFUL_LIQ_RATIO:
            side = "short" if direction == "short" else "long"
            components.append(
                Component(
                    "realized_liquidations",
                    _clamp(ratio * 20.0) * 0.5,
                    f"{side} liquidations over 24h are {ratio:.2%} of open interest — forced closure underway",
                )
            )
    return components, features


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def compute_tape(
    candles: list[CandleRow],
    *,
    direction: Direction,
    atr_pct: float | None,
    anchor_bars: int = TAPE_ANCHOR_BARS,
) -> Tape:
    """Has the qualifying move already happened, and on what volume?

    Runs the locked event arithmetic (``max(K_ATR x ATR%, MIN_MOVE_PCT)``)
    *backwards* over the trailing window: from the close ``anchor_bars`` ago,
    how far has the directional extreme travelled, and how much of that is still
    retained at the last close.

    Sharing the threshold with :func:`label_squeeze_event` is the point. If the
    tape used its own definition of "a move", the page could show "not started"
    beside a probability forecasting an event that, by its own definition, had
    already fired.

    Volume is reported as a ratio against the trailing MEDIAN, not the mean: one
    prior spike drags a mean far enough that the next genuine spike reads as
    ordinary, and the whole point of the field is to catch the genuine one.
    """
    threshold_pct = max(LABEL_K_ATR * atr_pct, LABEL_MIN_MOVE_PCT) if atr_pct and atr_pct > 0 else None
    empty = Tape(
        excursion_pct=None,
        retained_pct=None,
        threshold_pct=threshold_pct,
        progress=None,
        status="not_started",
        volume_ratio=None,
        volume_z=None,
        anchor_bars=anchor_bars,
    )
    if len(candles) < anchor_bars + 2:
        return empty

    window = candles[-anchor_bars:]
    anchor = candles[-(anchor_bars + 1)].close
    last_close = candles[-1].close
    if anchor <= 0.0:
        return empty

    if direction == "short":
        excursion_pct = (max(c.high for c in window) / anchor - 1.0) * 100.0
        retained_pct = (last_close / anchor - 1.0) * 100.0
        invalidation_price = min(c.low for c in window)
    else:
        excursion_pct = (1.0 - min(c.low for c in window) / anchor) * 100.0
        retained_pct = (1.0 - last_close / anchor) * 100.0
        invalidation_price = max(c.high for c in window)

    progress = (excursion_pct / threshold_pct) if threshold_pct else None
    status: MoveStatus = "not_started"
    if progress is not None:
        if progress >= 1.0:
            # Cleared the bar — but a spike that gave itself back is not a
            # squeeze in progress, it is one that already failed.
            retention = (retained_pct / excursion_pct) if excursion_pct > 0 else 0.0
            status = "fired" if retention >= _TAPE_RETENTION_FLOOR else "faded"
        elif progress >= _TAPE_UNDERWAY:
            status = "underway"
        elif progress >= _TAPE_STARTING:
            status = "starting"

    volumes = [c.volume for c in candles[-(TAPE_VOLUME_WINDOW + 1) :]]
    baseline = _median(volumes[:-1])
    volume_ratio = (volumes[-1] / baseline) if baseline and baseline > 0 else None

    return Tape(
        excursion_pct=round(excursion_pct, 4),
        retained_pct=round(retained_pct, 4),
        threshold_pct=None if threshold_pct is None else round(threshold_pct, 4),
        progress=None if progress is None else round(progress, 4),
        status=status,
        volume_ratio=None if volume_ratio is None else round(volume_ratio, 4),
        volume_z=causal_zscore(volumes),
        anchor_bars=anchor_bars,
        anchor_price=anchor,
        invalidation_price=invalidation_price,
    )


def label_squeeze_event(
    *,
    entry_close: float,
    forward_highs: list[float],
    forward_lows: list[float],
    oi_from_entry: list[float],
    atr_pct: float,
    direction: Direction,
) -> bool | None:
    """Did a forced-covering event occur over the forward window? (brief §3)

    Two conditions, BOTH required:

    1. **MOVE** — the forward extreme clears ``max(K_ATR x ATR%, MIN_MOVE_PCT)``.
    2. **COVER** — open interest falls at least ``OI_DROP_PCT`` from its peak up
       to the extreme, measured at or after the bar that achieved the extreme.

    Condition 2 is the whole point. Without it this is a "did price move" label,
    which prior research already tested and killed
    (``2026-06-25-derivatives-positioning-data-spec.md`` §8); a model fitted on
    that would look healthy in-sample and forecast nothing. The OI decline is
    what distinguishes shorts being *forced* out from an ordinary rally.

    ``oi_from_entry`` is the OI series starting at the entry bar and covering the
    whole forward window. Returns None when the inputs are too short to decide,
    which the caller must treat as "not yet labelled", never as False.
    """
    horizon = len(forward_highs)
    if horizon == 0 or len(forward_lows) != horizon or len(oi_from_entry) < horizon + 1:
        return None
    if entry_close <= 0 or atr_pct <= 0:
        return None

    threshold_pct = max(LABEL_K_ATR * atr_pct, LABEL_MIN_MOVE_PCT)
    if direction == "short":
        moves = [(high / entry_close - 1.0) * 100.0 for high in forward_highs]
    else:
        moves = [(1.0 - low / entry_close) * 100.0 for low in forward_lows]

    best = max(moves)
    if best < threshold_pct:
        return False

    extreme_offset = moves.index(best)
    # oi_from_entry[0] is the entry bar; forward bar k is at index k+1.
    peak = max(oi_from_entry[: extreme_offset + 2])
    if peak <= 0:
        return False
    trough_after = min(oi_from_entry[extreme_offset + 1 :])
    drop_pct = (1.0 - trough_after / peak) * 100.0
    return drop_pct >= LABEL_OI_DROP_PCT


# --- assembly ---------------------------------------------------------------

#: Block weights. Crowding alone is deliberately NOT enough to top the ranking —
#: the L/S-extremes study found crowding on its own predicts nothing. Cost and
#: trigger proximity are what turn a crowded book into a squeeze setup.
_BLOCK_WEIGHTS: dict[str, float] = {
    "crowding": 0.22,
    "cost": 0.24,
    "fuel": 0.20,
    "trigger": 0.18,
    "flow": 0.08,
    "volatility": 0.08,
}


def _band_for(score: float) -> Band:
    for threshold, label in _BAND_THRESHOLDS:
        if score >= threshold:
            return label  # type: ignore[return-value]
    return "quiet"


def compute_squeeze_read(
    candles: list[CandleRow],
    oi_points: list[OpenInterestPoint],
    funding: list[FundingPoint],
    realized_liquidations: LiquidationTotals,
    *,
    direction: Direction,
) -> SqueezeRead:
    """Full decomposed squeeze read for one symbol and direction.

    Raises :class:`SqueezeComputationError` when the window is too short for the
    trailing statistics to mean anything — returning a confident-looking score
    from 20 candles would be worse than returning nothing.
    """
    if len(candles) < MIN_CANDLES:
        raise SqueezeComputationError(f"need at least {MIN_CANDLES} candles, got {len(candles)}")
    atr = wilder_atr(candles)
    if atr is None or atr <= 0.0:
        raise SqueezeComputationError("ATR unavailable — candle window too short or degenerate")

    taker_ratios = [p.taker_ls_vol_ratio for p in oi_points if p.taker_ls_vol_ratio is not None]
    # The newest PRESENT notional, not the newest row's. A poll that wrote
    # positioning without open interest would otherwise hand every ratio below
    # a denominator of zero — silently dropping two components and rendering
    # days-to-cover as a confident 0.00.
    oi_usd = next((p.oi_usd for p in reversed(oi_points) if p.oi_usd is not None and p.oi_usd > 0), None)
    fuel = model_liquidation_fuel(oi_points, candles, direction=direction)

    blocks: dict[str, list[Component]] = {}
    features: dict[str, float | None] = {}
    # Whether the block's INPUTS were present, which is a different question
    # from whether it produced a component. A live feed that stays quiet and a
    # dead feed look identical in the output otherwise, and only one of them is
    # something the operator needs to act on.
    # A row with positioning but no open interest is NOT a healthy crowding
    # feed: the block's OI half is missing, and until this was named the gap
    # travelled as evidence instead of as an absence.
    has_oi = any(p.oi_usd is not None and p.oi_usd > 0 for p in oi_points)
    available = {
        "crowding": bool(oi_points),
        "cost": bool(funding),
        "fuel": has_oi,
        "trigger": True,
        "flow": bool(taker_ratios),
        "volatility": True,
    }

    for name, (components, block_features) in {
        "crowding": _crowding_components(oi_points, direction=direction),
        "cost": _cost_components(funding, direction=direction),
        "fuel": _fuel_components(fuel, realized_liquidations, direction=direction, oi_usd=oi_usd),
        "trigger": _trigger_components(candles, direction=direction, atr=atr),
        "flow": _flow_components(candles, taker_ratios, direction=direction),
        "volatility": _volatility_components(candles, atr=atr),
    }.items():
        blocks[name] = components
        features.update(block_features)

    # Each block contributes its weight times the mean of its components, so a
    # block with more components does not silently outweigh a sparser one.
    score = 0.0
    notes: list[str] = []
    ordered: list[Component] = []
    for name, weight in _BLOCK_WEIGHTS.items():
        components = blocks.get(name, [])
        ordered.extend(components)
        if not components:
            if not available.get(name, False):
                notes.append(f"{name}: feed unavailable")
            continue
        score += weight * _mean([c.value for c in components])

    if oi_usd is not None and oi_usd > 0 and oi_points and oi_points[-1].circulating_supply:
        supply = oi_points[-1].circulating_supply or 0.0
        market_cap = supply * candles[-1].close
        if market_cap > 0:
            features["oi_to_mcap"] = oi_usd / market_cap

    daily_quote_volume = sum(c.quote_volume for c in candles[-24:])
    # Unguarded, this wrote days_to_cover = 0.00 from a missing notional — a
    # displayed column reading "the whole book covers instantly".
    if daily_quote_volume > 0 and oi_usd is not None and oi_usd > 0:
        features["days_to_cover"] = oi_usd / daily_quote_volume

    tape = compute_tape(candles, direction=direction, atr_pct=features.get("atr_pct"))
    # Flattened alongside the block features so the calibrated model, the ranked
    # table and the AI prompt all read the same numbers from one place. The
    # status itself is not a feature — it is a label on ``progress``.
    features["tape_excursion_pct"] = tape.excursion_pct
    features["tape_retained_pct"] = tape.retained_pct
    features["tape_progress"] = tape.progress
    features["volume_ratio"] = tape.volume_ratio
    features["volume_z"] = tape.volume_z
    for hours in (1, 4):
        if len(candles) > hours:
            prior = candles[-(hours + 1)].close
            if prior > 0:
                features[f"price_chg_{hours}h_pct"] = (candles[-1].close / prior - 1.0) * 100.0

    # Scores live in [0, 1]; negative evidence means "not a setup", which is the
    # floor, not a differently-interesting state.
    score = _clamp(score, low=0.0, high=1.0)
    return SqueezeRead(
        direction=direction,
        score=round(score, 4),
        band=_band_for(score),
        components=tuple(ordered),
        features=features,
        fuel=fuel,
        last_close=candles[-1].close,
        notes=tuple(notes),
        tape=tape,
    )
