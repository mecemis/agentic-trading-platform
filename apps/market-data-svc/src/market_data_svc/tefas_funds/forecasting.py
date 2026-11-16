"""Scoring the forward calls, so the surface can state its own hit rate.

An AI forecast that is never scored is unfalsifiable: it is read once, it reads
well, and nobody ever learns whether it was right. This module is the part that
makes the fund-level call honest rather than merely confident.

Two decisions decide whether the scoreboard means anything.

**A call is scored against CASH, not against zero.** "The fund rose" is close to
meaningless where a deposit account paid 40%: every direction the schema can
express is relative, so the scoring has to be too.

**"Not yet knowable" is not "wrong".** A horizon that has not elapsed leaves the
row unscored, and the scoreboard counts pending calls separately. Folding them
in as misses would understate the method for months and then overstate it as
they resolve.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

#: When each horizon becomes scorable, in days. Short is three months, medium
#: twelve, long thirty — the far end of each stated range, so a call is never
#: marked wrong before the period it was made for has actually run.
HORIZON_DAYS: dict[str, int] = {"kisa": 92, "orta": 366, "uzun": 913}

#: Inside this band a call of "beats cash" or "lags cash" is treated as having
#: landed either way rather than being decided by rounding. Two hundredths of a
#: percentage point of drift should not flip a verdict.
_TIE_BAND_PP = 0.5


@dataclass(frozen=True)
class Scored:
    """One resolved call."""

    forecast_id: int
    realised_pct: float
    cash_pct: float | None
    hit: bool


def cash_return_pct(*, annual_rate_pct: float | None, days: int) -> float | None:
    """What a deposit account earned over the same days, in percent."""
    if annual_rate_pct is None or days <= 0:
        return None
    return float((1.0 + annual_rate_pct / 100.0) ** (days / 365.0) - 1.0) * 100.0


def judge(direction: str, *, realised_pct: float, cash_pct: float | None, inflation_pct: float | None) -> bool:
    """Whether a call landed.

    ``belirsiz`` and ``nakde_esit`` are scored as hits only when the outcome
    really was inside the tie band. Treating "close to cash" as always-right
    would make it the dominant answer and empty the scoreboard of meaning;
    treating it as always-wrong would punish the model for the honest one.

    They are graded identically but stored apart on purpose: the board forecast
    saying "no call" and the single-fund read predicting a draw are different
    claims, and a reader should be able to tell them apart even where the
    arithmetic that settles them is the same.
    """
    if direction == "nakdi_yener":
        return cash_pct is not None and realised_pct > cash_pct + _TIE_BAND_PP
    if direction == "enflasyonu_yener":
        return inflation_pct is not None and realised_pct > inflation_pct + _TIE_BAND_PP
    if direction == "geride_kalir":
        return cash_pct is not None and realised_pct < cash_pct - _TIE_BAND_PP
    if direction in ("belirsiz", "nakde_esit"):
        return cash_pct is not None and abs(realised_pct - cash_pct) <= _TIE_BAND_PP
    return False


def realised_return_pct(*, base_price: float, later_price: float) -> float | None:
    if base_price <= 0:
        return None
    return (later_price / base_price - 1.0) * 100.0


def elapsed_days(base: date, later: date) -> int:
    return max((later - base).days, 0)
