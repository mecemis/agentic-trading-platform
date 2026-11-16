"""What the fund universe did on its last session.

The daily move is the one figure this lane had no answer for: every measure it
carries is trailing a month or more, and an operator watching a position wants
to know what happened today. It is derived from the two most recent stored
sessions rather than fetched — the formula is TEFAS's own, verified exact
against its ``gunlukGetiri`` field, and deriving it is one query for the whole
universe instead of one call per fund.

Two things this module is careful about.

**A day is noise.** A fund's daily move says nothing about whether it is a good
fund; the research on this lane measured that past return does not persist, and
a single session is the shortest, noisiest version of past return there is. So
the day view reports what moved and by how much, and never ranks funds by it or
implies the movers are worth buying.

**The day is only meaningful against the day's alternative.** A deposit account
pays every calendar day, so the comparison line is the deposit rate prorated to
the days actually elapsed between the two sessions — over a weekend that is
three days of interest, not one.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date
from typing import Any

#: Movers listed per side. Enough to see the shape of the day, few enough that
#: the list is read rather than scrolled.
_MOVERS = 8

#: A category needs more than a handful of members before its median describes
#: the category rather than two funds.
_MIN_CATEGORY_MEMBERS = 5


@dataclass(frozen=True)
class CategoryDay:
    """One category's session."""

    kategori: str
    fon_sayisi: int
    medyan_pct: float
    yukselen: int
    dusen: int


def cash_day_pct(*, annual_rate_pct: float | None, days: int) -> float | None:
    """What a deposit account paid over the same span.

    Prorated by calendar days, not sessions: money in a deposit account earns
    over the weekend and money in a fund does not, and a Monday move compared
    against one day of interest would flatter every fund every week.
    """
    if annual_rate_pct is None or days <= 0:
        return None
    return float((1.0 + annual_rate_pct / 100.0) ** (days / 365.0) - 1.0) * 100.0


def elapsed_days(previous: date | None, session: date | None) -> int:
    if previous is None or session is None:
        return 0
    return max((session - previous).days, 0)


def summarise(rows: list[dict[str, Any]], *, deposit_rate_pct: float | None) -> dict[str, Any]:
    """Breadth, the category medians, and the day's extremes."""
    if not rows:
        return {
            "seans": None,
            "onceki_seans": None,
            "fon_sayisi": 0,
            "kategoriler": [],
            "yukselenler": [],
            "dusenler": [],
        }

    moves = [(row, float(row["gunluk_getiri_pct"])) for row in rows]
    session = rows[0].get("seans")
    previous = rows[0].get("onceki_seans")
    days = elapsed_days(previous, session)

    up = sum(1 for _, m in moves if m > 0)
    down = sum(1 for _, m in moves if m < 0)

    by_category: dict[str, list[float]] = {}
    for row, move in moves:
        by_category.setdefault(str(row.get("kategori") or "?"), []).append(move)
    categories = [
        vars(
            CategoryDay(
                kategori=name,
                fon_sayisi=len(values),
                medyan_pct=statistics.median(values),
                yukselen=sum(1 for v in values if v > 0),
                dusen=sum(1 for v in values if v < 0),
            )
        )
        for name, values in by_category.items()
        if len(values) >= _MIN_CATEGORY_MEMBERS
    ]
    categories.sort(key=lambda c: c["medyan_pct"], reverse=True)

    ordered = sorted(moves, key=lambda pair: pair[1], reverse=True)
    return {
        "seans": session,
        "onceki_seans": previous,
        "gecen_gun": days,
        "fon_sayisi": len(moves),
        "yukselen": up,
        "dusen": down,
        "yatay": len(moves) - up - down,
        "medyan_pct": statistics.median([m for _, m in moves]),
        # The day's alternative, over the same calendar span. Without it a
        # +0.1% day reads as a gain when cash paid +0.33% over the weekend.
        "nakit_gun_pct": cash_day_pct(annual_rate_pct=deposit_rate_pct, days=days),
        "kategoriler": categories,
        "yukselenler": [_mover(row, move) for row, move in ordered[:_MOVERS]],
        "dusenler": [_mover(row, move) for row, move in ordered[-_MOVERS:][::-1]],
    }


def _mover(row: dict[str, Any], move: float) -> dict[str, Any]:
    return {
        "fon_kodu": row["fon_kodu"],
        "fon_unvan": row.get("fon_unvan"),
        "kategori": row.get("kategori"),
        "gunluk_getiri_pct": move,
        "fiyat": row.get("fiyat"),
        "portfoy_buyukluk": row.get("portfoy_buyukluk"),
    }
