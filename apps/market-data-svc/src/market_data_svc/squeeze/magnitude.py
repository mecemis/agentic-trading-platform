"""How far price travels WHEN an event fires — measured, conditional, not a forecast.

The calibrated model answers "will a forced-covering event occur". It says
nothing about size, which is the other half of what an operator needs: a 24-hour
flush worth 3% and one worth 12% call for different stop placement even at
identical probability.

This module supplies the missing half, and it is deliberately **not** a second
model. There is no fitting, no gate and no trial here — only a descriptive
statistic over the label that was already locked and walk-forward validated:

    given the event fired, how big was the excursion that satisfied it?

Measured offline over the same 7-symbol hourly panel the calibration used, so
the labels are identical to the validated ones.

**Provenance.** Only public market data went in: Binance USDT-M perpetual
hourly candles, hourly open interest and funding events for BTC, ETH, SOL,
BNB, DOGE, AVAX and ADA, roughly five years per symbol (about 46k candles and
41k open-interest hours each; BTC's candle history is longer). No account,
order or strategy data is involved. A bar is an *event* when, within the
horizon, price moves by at least the label threshold ``max(LABEL_K_ATR x
ATR%, LABEL_MIN_MOVE_PCT)`` in the squeeze direction while open interest falls
by at least ``LABEL_OI_DROP_PCT`` from its in-window peak (see ``logic``). For every bar the realised
excursion is divided by that bar's own threshold; the tables below are the
pooled p25/p50/p75 of that ratio over event bars, the median over non-event
bars, and the sample sizes. Re-measuring means rebuilding that panel from the
same public sources, recomputing the ratio with the label from ``logic``, and
bumping ``MAGNITUDE_VERSION``.

**Why the unit is a multiple of the threshold, not of ATR or a raw percentage.**
The panel covers 7 majors; the page ranks ~120 symbols including thin listings.
A raw percentage cannot transfer between them, and neither, it turns out, can an
ATR multiple — that varies 4.5x to 7.1x across the seven. The multiple of the
symbol's *own* label threshold is stable at 1.33-1.49 across all of them,
because the threshold ``max(2 x ATR%, 5%)`` already absorbs the volatility
difference (the 5% floor binds for the calm symbols, 2 x ATR for the wild ones).
That stability is the entire licence for applying these numbers off-panel, and
if a re-measurement loses it, this must stop shipping.

**The floor is mechanical; the multiple is the finding.** An event cannot fire
below the threshold — condition (1) of the label *is* that inequality. So the
conditional median being above the threshold is arithmetic, not evidence. What
is evidence is how far above (1.42x at 24h) and, more importantly, that bars
where no event fired travelled only 0.35x the same threshold. That ~4x
separation is what makes the number worth rendering.
"""

from __future__ import annotations

from dataclasses import dataclass

from market_data_svc.squeeze.logic import LABEL_K_ATR, LABEL_MIN_MOVE_PCT, Direction

#: Version of the measurement these constants came from. Bump when re-measured
#: so a stale artifact and a stale number cannot be confused for a fresh one.
MAGNITUDE_VERSION = "v1"

#: Pooled excursion as a multiple of the symbol's own label threshold, per
#: (direction, horizon), as (p25, p50, p75). Per-symbol p50 spread, for the record:
#: short/24h 1.33-1.49, long/24h 1.37-1.45, short/72h 1.47-1.80, long/72h
#: 1.51-1.80.
_EVENT_MULTIPLES: dict[tuple[str, int], tuple[float, float, float]] = {
    ("short", 24): (1.170, 1.423, 1.880),
    ("long", 24): (1.176, 1.422, 1.868),
    ("short", 72): (1.274, 1.664, 2.391),
    ("long", 72): (1.286, 1.682, 2.383),
}

#: Median excursion on bars where NO event fired, same unit. This is the control
#: that stops the conditional median from being read as "what this symbol will
#: do" — it is what the same symbol does when nothing happens.
_QUIET_MULTIPLES: dict[tuple[str, int], float] = {
    ("short", 24): 0.348,
    ("long", 24): 0.333,
    ("short", 72): 0.473,
    ("long", 72): 0.435,
}

#: Sample size behind each cell, carried so a client can weigh the number.
_SAMPLE_SIZES: dict[tuple[str, int], int] = {
    ("short", 24): 24_809,
    ("long", 24): 49_185,
    ("short", 72): 82_811,
    ("long", 72): 111_889,
}

#: [p1, p99] of ``atr_pct`` across the measurement panel — the volatility range
#: the multiples were actually observed over.
_ATR_SUPPORT = (0.291, 3.558)

#: How far past that support a symbol must sit before the multiple is called
#: extrapolated, as a fraction of the support's own width. Same constant and
#: same reasoning as ``model.EXTRAPOLATION_MARGIN``: p1/p99 means 2% of the
#: panel itself sits outside, so flagging at the exact bound would fire
#: constantly and train the reader to ignore it. At this margin it fires on
#: about 15% of a live scan — the genuinely wild listings, which is the point.
EXTRAPOLATION_MARGIN = 0.25

#: Note attached to a flagged cell. The threshold stays exact either way — it is
#: arithmetic on this symbol's own ATR — so only the multiple is in question.
EXTRAPOLATION_NOTE = (
    "This symbol is far more volatile than any in the measurement panel, so the typical/range "
    "figures extrapolate a multiple that was never observed at this volatility. The qualifying "
    "threshold is unaffected — it is computed from this symbol's own ATR."
)


@dataclass(frozen=True)
class ExpectedMove:
    """Conditional move size for one symbol, direction and horizon.

    Every field is conditional on the event occurring. None of them is an
    expected return: multiplying ``typical_pct`` by the probability would
    produce a tradability claim that two separate studies answered negatively,
    and the surface must not imply one.
    """

    #: The move that DEFINES an event here: ``max(2 x ATR%, 5%)``. Deterministic
    #: from this symbol's own volatility — no measurement involved.
    threshold_pct: float
    #: Median excursion given the event fired.
    typical_pct: float
    #: p25 / p75 of the same conditional distribution.
    low_pct: float
    high_pct: float
    #: Median excursion on bars where no event fired — the "so what" anchor.
    quiet_pct: float
    #: True when the 5% floor set the threshold rather than volatility, i.e. the
    #: symbol is calm enough that the label's floor is doing the work.
    floor_binds: bool
    #: True when this symbol's volatility sits materially outside the panel the
    #: multiples were measured on. ``threshold_pct`` stays exact; the rest is an
    #: extrapolation and says so.
    extrapolated: bool
    sample_size: int
    version: str = MAGNITUDE_VERSION


def expected_move(*, atr_pct: float | None, direction: Direction, horizon: int) -> ExpectedMove | None:
    """Conditional move size, or None when it cannot be stated honestly.

    Returns None for a missing or degenerate ATR (nothing to scale) and for any
    (direction, horizon) that was never measured — an unmeasured cell must show
    nothing rather than borrow another cell's multiple.
    """
    if atr_pct is None or not (atr_pct > 0.0):
        return None
    key = (str(direction), int(horizon))
    multiples = _EVENT_MULTIPLES.get(key)
    quiet = _QUIET_MULTIPLES.get(key)
    if multiples is None or quiet is None:
        return None

    threshold = max(LABEL_K_ATR * atr_pct, LABEL_MIN_MOVE_PCT)
    p25, p50, p75 = multiples
    low, high = _ATR_SUPPORT
    margin = (high - low) * EXTRAPOLATION_MARGIN
    return ExpectedMove(
        threshold_pct=round(threshold, 2),
        typical_pct=round(threshold * p50, 2),
        low_pct=round(threshold * p25, 2),
        high_pct=round(threshold * p75, 2),
        quiet_pct=round(threshold * quiet, 2),
        floor_binds=LABEL_K_ATR * atr_pct < LABEL_MIN_MOVE_PCT,
        extrapolated=atr_pct > high + margin,
        sample_size=_SAMPLE_SIZES.get(key, 0),
    )


#: Rendered wherever the numbers are. Deliberately blunt about the one misuse
#: that would matter — probability x magnitude is an expected return, and this
#: family has no positive one.
DISCLAIMER = (
    "Conditional on the event occurring, not a forecast of it. Measured over 7 symbols "
    "as a multiple of this symbol's own event threshold. Do NOT multiply by the probability — "
    "that would be an expected return, and this family was tested for one twice and did not have it."
)


def expected_move_payload(*, atr_pct: float | None, direction: Direction, horizon: int) -> dict[str, object] | None:
    """API shape for one cell, or None when there is nothing honest to say."""
    move = expected_move(atr_pct=atr_pct, direction=direction, horizon=horizon)
    if move is None:
        return None
    payload: dict[str, object] = {
        "threshold_pct": move.threshold_pct,
        "typical_pct": move.typical_pct,
        "low_pct": move.low_pct,
        "high_pct": move.high_pct,
        "quiet_pct": move.quiet_pct,
        "floor_binds": move.floor_binds,
        "extrapolated": move.extrapolated,
        "sample_size": move.sample_size,
        "version": move.version,
        "disclaimer": DISCLAIMER,
    }
    if move.extrapolated:
        payload["extrapolation_note"] = EXTRAPOLATION_NOTE
    return payload
