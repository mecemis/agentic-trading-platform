"""What a hand-entered holding is worth, and what it cost to hold it.

Pure functions over one holding plus the fund's stored session. The valuation
itself is arithmetic; everything interesting here is a refusal.

**Cash is the comparison, not the nominal gain.** A holding up 25% since March
sounds like a gain and is a loss if a deposit account paid 30% over the same
days. The view therefore reports both, and the deposit figure is computed over
the ACTUAL holding period rather than a trailing window, because the operator
bought on a specific day.

**A split invalidates the quantity.** TEFAS restates unit counts — eight times in
five years, once at ten thousand to one — and the number the operator wrote down
is then no longer what they own. A holding spanning a split is flagged and its
return is withheld: computing it from a stale unit count produces a plausible,
completely wrong number, which is worse than a gap.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

#: Sessions in a Turkish trading year, used to compound the deposit rate over a
#: holding period expressed in calendar days.
_DAYS_PER_YEAR = 365.0


@dataclass(frozen=True)
class HoldingValuation:
    """One holding, valued against cost and against cash."""

    holding_id: int
    fon_kodu: str
    adet: float
    birim_maliyet: float
    alim_tarihi: date
    #: The fund's latest stored price, and the session it belongs to.
    son_fiyat: float | None
    son_seans: date | None

    maliyet: float
    deger: float | None
    kar_zarar: float | None
    getiri_pct: float | None
    #: What the same money would be worth in a deposit account over the same
    #: days, and the difference. None where no deposit rate is stored.
    nakit_deger: float | None
    nakit_farki: float | None
    gun_sayisi: int | None
    #: True when a unit split falls between purchase and now, which makes the
    #: recorded quantity — and therefore everything derived from it — unreliable.
    bolunme_var: bool


def value_holding(
    *,
    holding_id: int,
    fon_kodu: str,
    adet: float,
    birim_maliyet: float,
    alim_tarihi: date,
    son_fiyat: float | None,
    son_seans: date | None,
    deposit_rate_pct: float | None,
    split_dates: frozenset[date] = frozenset(),
) -> HoldingValuation:
    """Value one holding. Returns absences rather than guesses."""
    cost = adet * birim_maliyet
    # A split between purchase and now restates the units, so the stored
    # quantity is stale and every figure derived from it would be wrong while
    # looking entirely plausible.
    split_in_window = any(alim_tarihi < day for day in split_dates)

    value: float | None = None
    if son_fiyat is not None and not split_in_window:
        value = adet * son_fiyat

    days: int | None = None
    if son_seans is not None:
        days = max((son_seans - alim_tarihi).days, 0)

    cash_value: float | None = None
    if deposit_rate_pct is not None and days is not None and cost > 0:
        cash_value = cost * (1.0 + deposit_rate_pct / 100.0) ** (days / _DAYS_PER_YEAR)

    return HoldingValuation(
        holding_id=holding_id,
        fon_kodu=fon_kodu,
        adet=adet,
        birim_maliyet=birim_maliyet,
        alim_tarihi=alim_tarihi,
        son_fiyat=son_fiyat,
        son_seans=son_seans,
        maliyet=cost,
        deger=value,
        kar_zarar=(value - cost) if value is not None else None,
        getiri_pct=((value / cost - 1.0) * 100.0) if value is not None and cost > 0 else None,
        nakit_deger=cash_value,
        nakit_farki=(value - cash_value) if value is not None and cash_value is not None else None,
        gun_sayisi=days,
        bolunme_var=split_in_window,
    )


@dataclass(frozen=True)
class PortfolioSummary:
    """The book as a whole.

    Totals are computed only over holdings that could be valued. A holding
    blocked by a split contributes its cost but not a value, so including it in
    a total return would mix a real number with a missing one — the count of
    excluded rows travels alongside so the page can say why the total is partial.
    """

    toplam_maliyet: float
    #: Cost of the positions that COULD be valued. Separate from
    #: ``toplam_maliyet`` because the two differ whenever a holding is blocked,
    #: and a reader subtracting the wrong one from the total value gets a
    #: profit figure that disagrees with the one beside it.
    degerlenen_maliyet: float
    toplam_deger: float | None
    toplam_kar_zarar: float | None
    toplam_getiri_pct: float | None
    nakit_deger: float | None
    nakit_farki: float | None
    pozisyon: int
    degerlenemeyen: int


def summarise(valuations: list[HoldingValuation]) -> PortfolioSummary:
    valued = [v for v in valuations if v.deger is not None]
    total_cost = sum(v.maliyet for v in valued)
    total_value = sum(v.deger or 0.0 for v in valued) if valued else None
    cash = [v.nakit_deger for v in valued if v.nakit_deger is not None]
    total_cash = sum(cash) if len(cash) == len(valued) and valued else None
    return PortfolioSummary(
        # Cost across EVERY holding, so the page can show what was spent even
        # where the current value cannot be established.
        toplam_maliyet=sum(v.maliyet for v in valuations),
        degerlenen_maliyet=total_cost,
        toplam_deger=total_value,
        toplam_kar_zarar=(total_value - total_cost) if total_value is not None else None,
        toplam_getiri_pct=(
            (total_value / total_cost - 1.0) * 100.0 if total_value is not None and total_cost > 0 else None
        ),
        nakit_deger=total_cash,
        nakit_farki=(total_value - total_cash) if total_value is not None and total_cash is not None else None,
        pozisyon=len(valuations),
        degerlenemeyen=len(valuations) - len(valued),
    )


def weights(valuations: list[HoldingValuation]) -> dict[int, float]:
    """Share of the valued book each holding represents, as percentages.

    Weights are over valued positions only. A holding with no value has no
    weight rather than a zero one: zero would say it is a negligible part of the
    book, when in fact its size is unknown.
    """
    valued = [v for v in valuations if v.deger is not None]
    total = sum(v.deger or 0.0 for v in valued)
    if total <= 0:
        return {}
    return {v.holding_id: (v.deger or 0.0) / total * 100.0 for v in valued}
