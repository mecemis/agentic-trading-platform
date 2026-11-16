"""Conditional move size for equities, measured from the symbol's own history.

The crypto magnitude module scales a set of multiples measured across a panel of
seven perpetuals. Those multiples describe crypto volatility and cannot be
carried over to a US equity — the same "2x ATR" event means something different
in a market with an overnight gap, a session close and no weekend.

So this measures instead of borrowing: run the LOCKED event definition
(``max(2 x ATR%, 5%)``) over this symbol's own daily bars, take the distribution
of forward excursions on the bars where it fired, and report the median with its
quartiles. The comparison figure — what an ordinary bar does — comes from the
same pass over the bars where nothing fired.

That makes the number smaller-sample and symbol-specific rather than pooled, and
``sample_size`` is reported so the reader can see which. A symbol without enough
history returns nothing at all rather than a borrowed multiple.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from market_data_svc.candle_query import CandleRow
from market_data_svc.squeeze.logic import LABEL_K_ATR, LABEL_MIN_MOVE_PCT, Direction

MAGNITUDE_VERSION = "equity-measured-v1"

#: Below this many usable observations the quartiles are noise. Two years of
#: sessions is ~500 bars, so this is reachable for any established listing and
#: unreachable for a recent IPO — which is the intent.
MIN_OBSERVATIONS = 120

DISCLAIMER = (
    "Conditional on the event occurring, not a forecast of it. Measured on THIS symbol's own daily "
    "history, not pooled across a panel. Do NOT multiply by the probability — that would be an "
    "expected return, and this family was tested for one twice and did not have it."
)


@dataclass(frozen=True)
class MeasuredMove:
    threshold_pct: float
    typical_pct: float
    low_pct: float
    high_pct: float
    quiet_pct: float
    floor_binds: bool
    sample_size: int
    version: str = MAGNITUDE_VERSION


def _quantile(sorted_values: list[float], q: float) -> float:
    """Linear-interpolated quantile of an already-sorted list."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = q * (len(sorted_values) - 1)
    low = int(position)
    high = min(low + 1, len(sorted_values) - 1)
    weight = position - low
    return sorted_values[low] * (1.0 - weight) + sorted_values[high] * weight


def measure_expected_move(
    candles: list[CandleRow],
    *,
    direction: Direction,
    atr_pct: float | None,
    horizon_bars: int,
) -> MeasuredMove | None:
    """Distribution of forward excursions, split by whether the event fired.

    Returns None when ATR is unavailable or the history is too short for the
    split to mean anything.
    """
    if atr_pct is None or not (atr_pct > 0.0):
        return None
    if len(candles) < MIN_OBSERVATIONS + horizon_bars + 1:
        return None

    threshold = max(LABEL_K_ATR * atr_pct, LABEL_MIN_MOVE_PCT)
    fired: list[float] = []
    quiet: list[float] = []

    for i in range(len(candles) - horizon_bars):
        entry = candles[i].close
        if entry <= 0.0:
            continue
        window = candles[i + 1 : i + 1 + horizon_bars]
        if not window:
            continue
        if direction == "short":
            excursion = (max(c.high for c in window) / entry - 1.0) * 100.0
        else:
            excursion = (1.0 - min(c.low for c in window) / entry) * 100.0
        # A negative excursion means price never moved the qualifying way at
        # all; it belongs in the quiet bucket at zero rather than dragging the
        # quiet median below zero, which would read as a move in the other
        # direction.
        excursion = max(excursion, 0.0)
        (fired if excursion >= threshold else quiet).append(excursion)

    if len(fired) + len(quiet) < MIN_OBSERVATIONS or not fired:
        return None

    fired.sort()
    quiet.sort()
    return MeasuredMove(
        threshold_pct=round(threshold, 2),
        typical_pct=round(_quantile(fired, 0.5), 2),
        low_pct=round(_quantile(fired, 0.25), 2),
        high_pct=round(_quantile(fired, 0.75), 2),
        quiet_pct=round(_quantile(quiet, 0.5) if quiet else 0.0, 2),
        floor_binds=LABEL_K_ATR * atr_pct < LABEL_MIN_MOVE_PCT,
        sample_size=len(fired),
    )


def measured_move_payload(
    candles: list[CandleRow],
    *,
    direction: Direction,
    atr_pct: float | None,
    horizon_bars: int,
) -> dict[str, Any] | None:
    """API shape for one cell, matching the crypto payload field for field."""
    move = measure_expected_move(candles, direction=direction, atr_pct=atr_pct, horizon_bars=horizon_bars)
    if move is None:
        return None
    return {
        "threshold_pct": move.threshold_pct,
        "typical_pct": move.typical_pct,
        "low_pct": move.low_pct,
        "high_pct": move.high_pct,
        "quiet_pct": move.quiet_pct,
        "floor_binds": move.floor_binds,
        # Never extrapolated by construction: it is this symbol's own history or
        # it is nothing.
        "extrapolated": False,
        "sample_size": move.sample_size,
        "version": move.version,
        "disclaimer": DISCLAIMER,
    }
