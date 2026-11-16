"""Pure squeeze evidence and scoring for US equities.

Same shape as the crypto core — decomposed components, a bounded ordering score,
direction-oriented arithmetic — over completely different evidence, because
equities publish none of what the crypto scan reads.

What is available, and what each half is for:

* **Short interest** (semi-monthly): the *stock*. How many shares are short, how
  that changed since the last settlement, and how many days of average volume it
  would take to buy back. Roughly ten days stale by publication.
* **Reg SHO short volume** (daily): the *flow*. How much of each session printed
  short. One session behind, and the only fresh short-side evidence equities
  have.

Both are needed. Heavy short interest with short selling already drying up is a
crowded position going nowhere; heavy short volume without a large position
behind it is day-trading noise.

What is NOT available, and is declared rather than quietly omitted:

* **Borrow cost.** The crypto scan's funding block is the carry that bleeds the
  crowded side. Equity borrow fees are not published free, so the equivalent
  block is a permanent gap and every equity read is weaker for it.
* **Float.** Short interest is reported in shares; without shares outstanding it
  cannot be expressed as a percentage of float, so it is shown as notional and
  as days-to-cover, which is what the days-to-cover metric was invented for.

There is no calibrated equity model. The score orders; it does not claim a
probability, and the API says ``calibrated: false`` for every equity row.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime

from market_data_svc.candle_query import CandleRow
from market_data_svc.squeeze.logic import (
    BB_PERIOD,
    Component,
    Direction,
    FuelLadder,
    SqueezeComputationError,
    SqueezeRead,
    _band_for,
    _clamp,
    _mean,
    bollinger_width_pct,
    causal_percentile,
    causal_zscore,
    compute_tape,
    realized_vol_pct,
    wilder_atr,
)

#: Daily bars needed before the trailing statistics mean anything. ~6 months.
MIN_CANDLES = 120
#: Sessions of Reg SHO history the flow block reads.
SHORT_VOLUME_WINDOW = 20
#: Trailing sessions for the trigger block's "recent high".
RECENT_EXTREME_LOOKBACK = 250
#: Sessions the tape looks back over. The crypto anchor is 24 HOURLY bars — one
#: day, the same span as its primary horizon. Reusing the number on a daily grid
#: would measure a five-week excursion against a one-session threshold, and it
#: did: every symbol in the first live scan read "already fired", which is a
#: column that has stopped saying anything. One trading week covers the 3-session
#: horizon with room either side.
TAPE_ANCHOR_SESSIONS = 5
#: Ladder bands, in days of average dollar volume rather than distance from
#: spot: an equity short has no liquidation price, so "how much forced buying
#: is within reach" is a question about time, not about price levels.
FUEL_BANDS_ADV_DAYS: tuple[float, ...] = (1.0, 3.0, 5.0)

#: Days-to-cover at which the crowding component saturates. Ten sessions of the
#: entire average volume is already an extreme, historically rare reading.
_DTC_SATURATION = 10.0
#: Short-interest change (%) between settlements at which the trend saturates.
_SI_CHANGE_SATURATION = 25.0

#: Block weights. Note what is NOT here: the crypto scan gives 0.24 to carry
#: cost, and equities have no free borrow-fee feed at all. Rather than spreading
#: that weight silently, the flow block (the only FRESH short-side evidence) is
#: weighted up and the absence is declared as a gap on every read.
_BLOCK_WEIGHTS: dict[str, float] = {
    "crowding": 0.30,
    "flow": 0.25,
    "trigger": 0.20,
    "volatility": 0.15,
    "fuel": 0.10,
}

HORIZONS_DOC: dict[str, str] = {
    "24": (
        "P(a forced-covering event within 1 session): max move >= max(2x ATR%, 5%). "
        "Equities publish no open interest, so the crypto scan's open-interest-drop "
        "condition cannot be applied here and the event is the move alone."
    ),
    "72": "Same event definition over 3 sessions",
}


@dataclass(frozen=True)
class ShortInterestSnapshot:
    """One settlement's short position for a symbol."""

    settlement_date: date
    short_qty: int
    previous_short_qty: int | None
    avg_daily_volume: int | None
    days_to_cover: float | None
    change_pct: float | None


@dataclass(frozen=True)
class ShortVolumePoint:
    """One session's short-printed share of consolidated volume."""

    trade_date: date
    short_volume: int
    short_exempt_volume: int
    total_volume: int

    @property
    def ratio(self) -> float:
        return self.short_volume / self.total_volume if self.total_volume > 0 else 0.0


def _crowding_components(
    snapshot: ShortInterestSnapshot | None,
) -> tuple[list[Component], dict[str, float | None]]:
    """Block A — how much has to be bought back, and is it still growing?"""
    components: list[Component] = []
    features: dict[str, float | None] = {}
    if snapshot is None:
        return components, features

    features["short_qty"] = float(snapshot.short_qty)
    features["avg_daily_volume"] = float(snapshot.avg_daily_volume or 0) or None
    dtc = snapshot.days_to_cover
    features["days_to_cover"] = dtc
    if dtc is not None and dtc > 0:
        components.append(
            Component(
                "days_to_cover",
                _clamp(dtc / _DTC_SATURATION),
                f"{dtc:.1f} days of average volume to buy the position back",
            )
        )

    change = snapshot.change_pct
    if change is None and snapshot.previous_short_qty:
        change = (snapshot.short_qty / snapshot.previous_short_qty - 1.0) * 100.0
    features["short_interest_chg_pct"] = change
    if change is not None:
        # Shorts still ADDING is fuel; shorts already covering is the setup
        # unwinding, and the negative contribution says so rather than being
        # dropped as "no signal".
        components.append(
            Component(
                "short_interest_trend",
                _clamp(change / _SI_CHANGE_SATURATION) * 0.8,
                (f"short interest {'up' if change >= 0 else 'down'} {abs(change):.1f}% since the previous settlement"),
            )
        )
    return components, features


def _flow_components(
    short_volume: list[ShortVolumePoint], candles: list[CandleRow]
) -> tuple[list[Component], dict[str, float | None]]:
    """Block B — are shorts still pressing, and is price absorbing it?

    The only evidence here that is not ten days old, which is why it carries
    more weight than the crypto scan gives its own flow block.
    """
    components: list[Component] = []
    features: dict[str, float | None] = {}
    if not short_volume:
        return components, features

    ratios = [p.ratio for p in short_volume][-SHORT_VOLUME_WINDOW:]
    latest = ratios[-1]
    features["short_volume_ratio"] = latest
    if len(ratios) >= 3:
        baseline = _mean(ratios[:-1])
        features["short_volume_ratio_20d"] = baseline
        # The z-score is reported but NOT what the component is built from: a
        # flat trailing window has zero dispersion and no z-score at all, and a
        # jump off a flat baseline is precisely the observation worth scoring.
        # Scoring the relative lift keeps the component defined everywhere.
        features["short_volume_z"] = causal_zscore(ratios)
        if baseline > 0:
            lift = latest / baseline - 1.0
            components.append(
                Component(
                    "short_volume_pressure",
                    # Half again the usual short share saturates the component.
                    _clamp(lift / 0.5) * 0.8,
                    f"{latest:.0%} of volume printed short vs a {baseline:.0%} trailing average",
                )
            )

    # Absorption: shorts pressing hard while price refuses to fall is the
    # equity mirror of the crypto flow divergence.
    if len(candles) >= 6 and latest > 0.5:
        price_chg = (candles[-1].close / candles[-6].close - 1.0) * 100.0
        features["price_chg_5d_pct"] = price_chg
        if price_chg >= 0:
            components.append(
                Component(
                    "flow_divergence",
                    _clamp(price_chg / 5.0) * 0.7,
                    f"short selling above half of volume while price is {price_chg:+.1f}% over 5 sessions",
                )
            )
    return components, features


def _trigger_components(
    candles: list[CandleRow], *, direction: Direction, atr: float
) -> tuple[list[Component], dict[str, float | None]]:
    """Block C — is price sitting under a level a break would run through?"""
    components: list[Component] = []
    features: dict[str, float | None] = {}
    last_close = candles[-1].close
    window = candles[-RECENT_EXTREME_LOOKBACK:]

    if direction == "short":
        extreme = max(c.high for c in window)
        distance = (extreme - last_close) / atr if atr > 0 else None
        label = "high"
    else:
        extreme = min(c.low for c in window)
        distance = (last_close - extreme) / atr if atr > 0 else None
        label = "low"

    features["distance_to_extreme_atr"] = distance
    # Same as the crypto block: the level itself, so a plan can be drawn at it.
    features["trigger_price"] = extreme
    if distance is not None:
        proximity = _clamp(1.0 - distance / 4.0, low=0.0)
        components.append(
            Component(
                "trigger_proximity",
                proximity,
                f"{distance:.1f} ATR from the {len(window)}-session {label}",
            )
        )
    return components, features


def _volatility_components(candles: list[CandleRow], *, atr: float) -> tuple[list[Component], dict[str, float | None]]:
    """Block D — coiled, and how violently would it move?"""
    components: list[Component] = []
    features: dict[str, float | None] = {}
    last_close = candles[-1].close

    # Daily bars: annualise over sessions, not hours.
    rv = realized_vol_pct(candles, window=min(len(candles) - 1, 250))
    if rv is not None:
        # realized_vol_pct annualises for an hourly grid; rescale to sessions.
        rv = rv / (24 * 365) ** 0.5 * (252**0.5)
    features["realized_vol_pct"] = rv
    features["atr_pct"] = (atr / last_close * 100.0) if last_close > 0 else None

    widths = [
        w for w in (bollinger_width_pct(candles[: i + 1]) for i in range(BB_PERIOD, len(candles))) if w is not None
    ]
    if len(widths) >= 3:
        pct = causal_percentile(widths)
        features["bb_width_pctile"] = pct
        if pct is not None:
            components.append(
                Component("compression", _clamp(1.0 - 2.0 * pct) * 0.6, f"Bollinger width at {pct:.0%} percentile")
            )
    return components, features


def model_cover_ladder(
    snapshot: ShortInterestSnapshot | None,
    last_close: float,
    *,
    bands_adv_days: tuple[float, ...] = FUEL_BANDS_ADV_DAYS,
) -> FuelLadder:
    """How much of the short position could be bought back within N days of ADV.

    Not a model of anything unobservable — unlike the crypto liquidation ladder
    this is arithmetic on two published numbers — but it is still capped by the
    position itself: you cannot buy back more than is short, however many days
    pass. ``assumption_based`` stays False for that reason.
    """
    if snapshot is None or last_close <= 0 or not snapshot.avg_daily_volume:
        return FuelLadder(
            assumption_based=False,
            unit="adv_days",
            bands_pct=bands_adv_days,
            notional_usd=tuple(0.0 for _ in bands_adv_days),
        )
    short_notional = snapshot.short_qty * last_close
    adv_notional = snapshot.avg_daily_volume * last_close
    return FuelLadder(
        assumption_based=False,
        unit="adv_days",
        bands_pct=bands_adv_days,
        notional_usd=tuple(min(short_notional, adv_notional * days) for days in bands_adv_days),
    )


def _fuel_components(
    snapshot: ShortInterestSnapshot | None, last_close: float
) -> tuple[list[Component], dict[str, float | None]]:
    """Block E — the absolute size of what must be bought back."""
    components: list[Component] = []
    features: dict[str, float | None] = {}
    if snapshot is None or last_close <= 0:
        return components, features

    short_notional = snapshot.short_qty * last_close
    features["short_notional_usd"] = short_notional
    if snapshot.avg_daily_volume:
        features["adv_usd"] = snapshot.avg_daily_volume * last_close

    # Log-scaled: the difference between a 50M and a 500M short position matters,
    # the difference between 500M and 5B much less — both are large enough that
    # the constraint is liquidity, which days-to-cover already carries.
    if short_notional > 0:
        magnitude = _clamp((math.log10(short_notional) - 7.0) / 2.5, low=0.0)
        components.append(
            Component(
                "short_notional",
                magnitude * 0.6,
                f"{short_notional / 1e6:.0f}M USD of stock to buy back at the current price",
            )
        )
    return components, features


def compute_equity_squeeze_read(
    candles: list[CandleRow],
    snapshot: ShortInterestSnapshot | None,
    short_volume: list[ShortVolumePoint],
    *,
    direction: Direction,
    now: datetime | None = None,
) -> SqueezeRead:
    """Full decomposed equity read for one symbol.

    Raises :class:`SqueezeComputationError` when the price history is too short
    for the trailing statistics — returning a confident-looking score from a
    handful of bars would be worse than returning nothing.
    """
    if len(candles) < MIN_CANDLES:
        raise SqueezeComputationError(f"need at least {MIN_CANDLES} daily candles, got {len(candles)}")
    atr = wilder_atr(candles)
    if atr is None or atr <= 0.0:
        raise SqueezeComputationError("ATR unavailable — candle window too short or degenerate")

    last_close = candles[-1].close
    fuel = model_cover_ladder(snapshot, last_close)

    blocks: dict[str, list[Component]] = {}
    features: dict[str, float | None] = {}
    available = {
        "crowding": snapshot is not None,
        "flow": bool(short_volume),
        "trigger": True,
        "volatility": True,
        "fuel": snapshot is not None,
    }

    for name, (components, block_features) in {
        "crowding": _crowding_components(snapshot),
        "flow": _flow_components(short_volume, candles),
        "trigger": _trigger_components(candles, direction=direction, atr=atr),
        "volatility": _volatility_components(candles, atr=atr),
        "fuel": _fuel_components(snapshot, last_close),
    }.items():
        blocks[name] = components
        features.update(block_features)

    score = 0.0
    notes: list[str] = [
        # Declared on EVERY equity read, not only when something is missing:
        # these two absences are structural, and a reader comparing an equity
        # row against a crypto one has to know the equity read is thinner.
        "borrow cost: no free feed — the carry that bleeds a crowded short is unmeasured here",
        "float: not ingested — short interest is shown as notional and days-to-cover, not as % of float",
    ]
    ordered: list[Component] = []
    for name, weight in _BLOCK_WEIGHTS.items():
        components = blocks.get(name, [])
        ordered.extend(components)
        if not components:
            if not available.get(name, False):
                notes.append(f"{name}: feed unavailable")
            continue
        score += weight * _mean([c.value for c in components])

    if snapshot is not None and now is not None:
        features["short_interest_age_days"] = float((now.date() - snapshot.settlement_date).days)

    tape = compute_tape(
        candles,
        direction=direction,
        atr_pct=features.get("atr_pct"),
        anchor_bars=TAPE_ANCHOR_SESSIONS,
    )
    features["tape_excursion_pct"] = tape.excursion_pct
    features["tape_retained_pct"] = tape.retained_pct
    features["tape_progress"] = tape.progress
    features["volume_ratio"] = tape.volume_ratio
    features["volume_z"] = tape.volume_z

    # No orientation flip on the total: each block already reads the direction
    # it was handed, and the long side is refused upstream for equities rather
    # than mirrored (there is no long-interest feed to mirror).
    score = _clamp(score, low=0.0, high=1.0)
    return SqueezeRead(
        direction=direction,
        score=round(score, 4),
        band=_band_for(score),
        components=tuple(ordered),
        features=features,
        fuel=fuel,
        last_close=last_close,
        notes=tuple(notes),
        tape=tape,
    )
