"""The macro path, derived from yardsticks already stored.

No new data source. The six trailing windows already held for every benchmark —
1, 3, 6, 12, 36 and 60 months — ARE a trajectory once each is annualised, and
the trajectory is what horizon reasoning needs. On 2026-08-31 they said
inflation is decelerating hard (50% over five years, 42% over three, 32% over
one, 24% annualised from the last month) while the deposit rate is rising (40%
trailing, 57% annualised from the last month). That single pair — a falling
price level against a rising cash hurdle — decides more about what a Turkish
fund has to clear than any headline does.

TCMB's EVDS service was checked and refused without a registered API key, so
this is the honest alternative rather than a compromise: the data is already
here, and it is the same series the fund returns are measured against, so the
macro block and the return table cannot disagree.

Annualising a one-month figure magnifies it — 14.8% in a month becomes 422% a
year — so every derived rate is labelled as an implied run-rate, never as a
forecast or an actual return.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

#: Windows the benchmarks are stored over, shortest first.
WINDOWS: tuple[int, ...] = (1, 3, 6, 12, 36, 60)

#: A run-rate has to move by more than this, in percentage points, before the
#: direction is called anything but flat. Below it the difference is inside what
#: a single month's noise does to an annualised figure.
_DIRECTION_EPS = 3.0


@dataclass(frozen=True)
class MacroSeries:
    """One yardstick's path across the stored windows."""

    kod: str
    #: Raw cumulative return per window, exactly as stored.
    donemsel: dict[int, float]
    #: The same figures expressed as an annual run-rate. A one-month reading
    #: annualises to something dramatic and is the least reliable of the set.
    yillik: dict[int, float]
    #: 'hizlaniyor' | 'yavasliyor' | 'yatay' — short-run run-rate against the
    #: twelve-month one, which is the comparison that says whether the recent
    #: past is unlike the year behind it.
    yon: str | None


def annualise(cumulative_pct: float, months: int) -> float:
    """A cumulative return over ``months`` as an annual run-rate, in percent."""
    return (math.pow(1.0 + cumulative_pct / 100.0, 12.0 / months) - 1.0) * 100.0


def direction(annualised: dict[int, float]) -> str | None:
    """Whether the recent run-rate is above or below the trailing year's.

    Read off the three-month window rather than the one-month: annualising a
    single month multiplies its noise twelvefold, and gold's last month alone
    implies 422% a year.
    """
    recent, baseline = annualised.get(3), annualised.get(12)
    if recent is None or baseline is None:
        return None
    if recent - baseline > _DIRECTION_EPS:
        return "hizlaniyor"
    if baseline - recent > _DIRECTION_EPS:
        return "yavasliyor"
    return "yatay"


def build(benchmarks: list[dict[str, Any]]) -> dict[str, MacroSeries]:
    """Group stored benchmark rows into one path per yardstick."""
    grouped: dict[str, dict[int, float]] = {}
    for row in benchmarks:
        code = str(row.get("benchmark_kod") or "")
        period = row.get("periyod")
        value = row.get("getiri")
        if not code or period is None or value is None:
            continue
        grouped.setdefault(code, {})[int(period)] = float(value)

    out: dict[str, MacroSeries] = {}
    for code, by_window in grouped.items():
        annualised = {m: annualise(v, m) for m, v in by_window.items() if m > 0}
        out[code] = MacroSeries(kod=code, donemsel=by_window, yillik=annualised, yon=direction(annualised))
    return out


@dataclass(frozen=True)
class CashHurdle:
    """What a fund has to clear, and whether that bar is moving.

    The two numbers a Turkish fund is judged against. Kept together because the
    interesting state is when they diverge: a falling price level with a rising
    deposit rate means the real bar is climbing even as inflation eases, which
    is what the stored windows showed on 2026-08-31.
    """

    enflasyon_12a: float | None
    enflasyon_yonu: str | None
    mevduat_12a: float | None
    mevduat_kosu_orani: float | None
    #: Deposit rate less inflation over the trailing year. The real return cash
    #: itself earned — and therefore the floor a fund has to beat to be worth
    #: any risk at all.
    reel_faiz: float | None


def cash_hurdle(series: dict[str, MacroSeries]) -> CashHurdle:
    inflation = series.get("TUFE")
    deposit = series.get("MEVDUAT FAIZI")
    inflation_12 = inflation.donemsel.get(12) if inflation else None
    deposit_12 = deposit.donemsel.get(12) if deposit else None
    return CashHurdle(
        enflasyon_12a=inflation_12,
        enflasyon_yonu=inflation.yon if inflation else None,
        mevduat_12a=deposit_12,
        # The recent run-rate, which is where the bar is heading rather than
        # where it has been.
        mevduat_kosu_orani=(deposit.yillik.get(1) if deposit else None),
        reel_faiz=(deposit_12 - inflation_12 if deposit_12 is not None and inflation_12 is not None else None),
    )
