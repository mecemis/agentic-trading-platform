"""Ready-made fund mixes, built for a goal rather than ranked on past return.

The construction rule comes straight out of this lane's own research, and it is
the reason this module does not do the obvious thing.

**Past return does not select funds here.** Persistence was measured over five
years of TEFAS data and there is none: the top-minus-bottom spread wins 38% of
periods, its sign flips between windows, and in equity funds last quarter's
winners went on to UNDERPERFORM. "Take the best five" is precisely the strategy
that was tested and failed, so it is not available to this builder.

What IS used splits by category, because the research found the exception:

* In **money-market and debt** funds a fund's standing genuinely persists — 29 of
  29 periods for money market — and it persists because the differentiator there
  is the cost and yield structure rather than a market call. Being cheap is a
  durable property. So consistency against the category median is used to
  select, as the best proxy available for a fee schedule this platform does not
  ingest.
* **Everywhere else** selection uses properties that are not past return at all:
  size and investor count (a fund that will still exist and can absorb an order),
  volatility fitting the goal, and declared risk.

**Manager discretion is not an asset class.** Serbest, Değişken, Fon Sepeti and
Karma funds are excluded from every mix — not because they are bad, but because
they have no defined role: 383 free funds run volatilities from 1.1% to 311%,
so the category median describes none of them. A weight cannot be assigned to a
label that means "the manager decides". That this excludes the single largest
category by assets — 3.39 trillion lira, and one of the two that lost to
inflation over the trailing year — is a finding, not an oversight.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: Categories with a defined structural role, and what that role is. Anything
#: not listed here cannot receive a weight.
CATEGORY_ROLES: dict[str, str] = {
    "Para Piyasası Şemsiye Fonu": "cash",
    "Borçlanma Araçları Şemsiye Fonu": "duration",
    "Katılım Şemsiye Fonu": "participation",
    "Kıymetli Madenler Şemsiye Fonu": "hedge",
    "Hisse Senedi Şemsiye Fonu": "growth",
}

#: Categories where a fund's relative standing was measured to persist, so past
#: relative performance is admissible as a selection input. Nowhere else.
PERSISTENT_CATEGORIES = frozenset({"Para Piyasası Şemsiye Fonu", "Borçlanma Araçları Şemsiye Fonu"})


@dataclass(frozen=True)
class Goal:
    """A stated objective and the category mix that serves it.

    Weights are an allocation decision, not a forecast. They say which risks the
    money is exposed to, which is a choice; they do not claim to know which will
    pay.
    """

    key: str
    #: Funds per category. More than one so a single manager's problem is not
    #: the whole sleeve, few enough that the operator can actually place them.
    per_category: int
    weights: dict[str, float]


GOALS: tuple[Goal, ...] = (
    Goal(
        key="enflasyondan_koru",
        per_category=2,
        # Anchored on the one category that lost nothing over the year: money
        # market drew down 0.0% at the median while returning 15.4pp above
        # inflation. The gold sleeve is small and deliberate — it is what earns
        # the real return when inflation runs, and it is also the only part
        # here that can fall 24% in a year.
        weights={
            "Para Piyasası Şemsiye Fonu": 60.0,
            "Katılım Şemsiye Fonu": 25.0,
            "Kıymetli Madenler Şemsiye Fonu": 15.0,
        },
    ),
    Goal(
        key="mevduati_yen",
        per_category=3,
        # The hard goal: only 433 of 909 funds with a one-year figure managed
        # it. Weighted towards the two categories whose MEDIAN member did —
        # money market by 7.2pp and participation by 4.9pp — with enough gold
        # to matter, since it beat cash by 13.7pp and is the only sleeve here
        # with a real chance of doing so again.
        weights={
            "Para Piyasası Şemsiye Fonu": 45.0,
            "Katılım Şemsiye Fonu": 30.0,
            "Kıymetli Madenler Şemsiye Fonu": 25.0,
        },
    ),
    Goal(
        key="uzun_vadeli_buyume",
        per_category=3,
        # Accepts drawdown for a multi-year horizon. Equity is included for its
        # structural role, NOT its record: over the trailing year Turkish equity
        # funds returned 2.6pp BELOW inflation and 10.9pp below cash. The money
        # market sleeve is ballast, not a view.
        weights={
            "Hisse Senedi Şemsiye Fonu": 40.0,
            "Kıymetli Madenler Şemsiye Fonu": 25.0,
            "Katılım Şemsiye Fonu": 15.0,
            "Para Piyasası Şemsiye Fonu": 20.0,
        },
    ),
)

GOAL_BY_KEY = {goal.key: goal for goal in GOALS}

#: A fund needs this many stored sessions to be selectable. Roughly a year:
#: below it the volatility and drawdown figures the mix is checked against do
#: not exist.
_MIN_SESSIONS = 240

#: Floor on fund size. Not a quality signal — a liquidity one. A fund of a few
#: million lira can close, and a model portfolio should not point at one.
_MIN_SIZE_TRY = 50_000_000.0

#: At most this many funds from one manager across the whole mix, so a single
#: firm's operational problem is not the entire portfolio.
_MAX_PER_MANAGER = 2

#: How far a fund's volatility may sit above its category's median before it is
#: treated as not doing that sleeve's job.
#:
#: Some categories are internally heterogeneous. Katılım spans money-market-like
#: funds at 1.4% volatility and gold participation funds at 27.3%, and selecting
#: on size alone put a gold fund into the sleeve meant to be the calm part of the
#: mix — the weights then describe a risk profile the portfolio does not have.
#: This is a RISK filter, not a return one: it asks whether the fund behaves like
#: its category, never whether it performed well.
_VOL_MULTIPLE_OF_CATEGORY = 2.5


def _num(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def eligible(row: dict[str, Any]) -> bool:
    """Whether a fund can appear in any mix at all.

    Every condition here is about whether the fund can be held and measured, not
    about whether it has done well.
    """
    if row.get("kategori") not in CATEGORY_ROLES:
        return False
    sessions = _num(row.get("seans_sayisi"))
    if sessions is None or sessions < _MIN_SESSIONS:
        return False
    size = _num(row.get("portfoy_buyukluk"))
    if size is None or size < _MIN_SIZE_TRY:
        return False
    # A fund with no measured volatility cannot be checked against the goal.
    return _num(row.get("vol_1y_pct")) is not None


def _selection_score(row: dict[str, Any], *, category: str) -> tuple[float, float]:
    """Ordering key within a category. Higher is selected first.

    In the two categories where standing was measured to persist, consistency
    leads — it is the closest thing to a fee schedule this data has. Everywhere
    else it is deliberately ignored and size decides, because size says the fund
    will still be there and past relative return says nothing about tomorrow.
    """
    size = _num(row.get("portfoy_buyukluk")) or 0.0
    if category in PERSISTENT_CATEGORIES:
        beaten = _num(row.get("kategori_yenilen_ay"))
        months = _num(row.get("kategori_ay_sayisi"))
        consistency = (beaten / months) if beaten is not None and months else 0.0
        return (consistency, size)
    return (0.0, size)


@dataclass(frozen=True)
class Pick:
    """One fund in a mix, with the weight it carries."""

    fon_kodu: str
    fon_unvan: str | None
    kategori: str
    kurucu_unvan: str | None
    agirlik_pct: float
    risk_degeri: int | None
    vol_1y_pct: float | None
    max_dd_1y_pct: float | None
    reel_getiri_1y: float | None
    mevduat_farki_1y: float | None
    tutarlilik: str | None
    #: Which rule put it here, so the page can show the reason per row.
    secim_gerekcesi: str


def _category_median_vol(rows: list[dict[str, Any]]) -> float | None:
    values = sorted(v for v in (_num(r.get("vol_1y_pct")) for r in rows) if v is not None)
    if not values:
        return None
    middle = len(values) // 2
    if len(values) % 2:
        return values[middle]
    return (values[middle - 1] + values[middle]) / 2.0


def build(goal: Goal, funds: list[dict[str, Any]]) -> tuple[list[Pick], dict[str, float]]:
    """Pick funds for a goal. Returns the picks and the achieved category weights.

    Where a category cannot be filled — too few eligible funds — its weight is
    NOT redistributed silently. The achieved weights come back alongside so the
    page can show that the mix is short rather than presenting a different
    portfolio under the same name.
    """
    pool = [row for row in funds if eligible(row)]
    by_category: dict[str, list[dict[str, Any]]] = {}
    for row in pool:
        by_category.setdefault(str(row["kategori"]), []).append(row)

    picks: list[Pick] = []
    achieved: dict[str, float] = {}
    manager_count: dict[str, int] = {}

    for category, weight in goal.weights.items():
        members = by_category.get(category, [])
        # Keep the sleeve behaving like its category. Without this, size alone
        # puts a 27%-volatility gold fund into the participation sleeve and the
        # stated weights stop describing the risk actually taken.
        ceiling = _category_median_vol(members)
        in_character = [
            row
            for row in members
            if ceiling is None or (_num(row.get("vol_1y_pct")) or 0.0) <= ceiling * _VOL_MULTIPLE_OF_CATEGORY
        ]
        candidates = sorted(
            in_character,
            key=lambda r: _selection_score(r, category=category),
            reverse=True,
        )
        chosen: list[dict[str, Any]] = []
        for row in candidates:
            manager = str(row.get("kurucu_unvan") or row.get("fon_kodu"))
            if manager_count.get(manager, 0) >= _MAX_PER_MANAGER:
                continue
            chosen.append(row)
            manager_count[manager] = manager_count.get(manager, 0) + 1
            if len(chosen) == goal.per_category:
                break
        if not chosen:
            achieved[category] = 0.0
            continue

        achieved[category] = weight
        share = weight / len(chosen)
        persistent = category in PERSISTENT_CATEGORIES
        for row in chosen:
            beaten, months = row.get("kategori_yenilen_ay"), row.get("kategori_ay_sayisi")
            picks.append(
                Pick(
                    fon_kodu=str(row["fon_kodu"]),
                    fon_unvan=row.get("fon_unvan"),
                    kategori=category,
                    kurucu_unvan=row.get("kurucu_unvan"),
                    agirlik_pct=share,
                    risk_degeri=row.get("risk_degeri"),
                    vol_1y_pct=_num(row.get("vol_1y_pct")),
                    max_dd_1y_pct=_num(row.get("max_dd_1y_pct")),
                    reel_getiri_1y=_num(row.get("reel_getiri_1y")),
                    mevduat_farki_1y=_num(row.get("mevduat_farki_1y")),
                    tutarlilik=(f"{beaten}/{months}" if beaten is not None and months else None),
                    secim_gerekcesi="consistency_and_size" if persistent else "size_only",
                )
            )
    return picks, achieved


@dataclass(frozen=True)
class MixProfile:
    """What the chosen mix looked like over the trailing year.

    Backward-looking by construction and labelled as such everywhere it is
    shown. It says what this set of risks has done, which is evidence about the
    ALLOCATION; it is not a projection, and the research says the individual
    funds' records do not carry forward.
    """

    #: Weighted mean of the constituents' volatility. An UPPER BOUND on the
    #: mix's own volatility, not an estimate of it: the parts do not move
    #: together, so the real figure is lower. Stated as a bound rather than
    #: computed from a covariance matrix, which would be the optimisation this
    #: builder deliberately does not do.
    volatilite_ust_sinir: float | None
    en_derin_dusus_ust_sinir: float | None
    reel_getiri_1y: float | None
    mevduat_farki_1y: float | None
    #: The same two figures for the CATEGORY MEDIAN at the same weights, which
    #: is what the allocation alone would have produced. The gap between this
    #: and the line above is the selection effect, and it can be enormous: the
    #: growth mix reads +49pp real while its equity category's median member
    #: was 2.6pp BELOW inflation, purely because size-based selection landed on
    #: funds that had a spectacular year. Publishing only the first number
    #: would present that accident as the allocation's merit.
    medyan_reel_getiri_1y: float | None
    medyan_mevduat_farki_1y: float | None
    kapsanan_agirlik: float


def profile(picks: list[Pick], category_medians: dict[str, dict[str, float | None]]) -> MixProfile:
    total = sum(p.agirlik_pct for p in picks)
    if total <= 0:
        return MixProfile(None, None, None, None, None, None, 0.0)

    def weighted(attr: str) -> float | None:
        parts: list[tuple[float, float]] = [
            (p.agirlik_pct, float(getattr(p, attr))) for p in picks if getattr(p, attr) is not None
        ]
        covered = sum(w for w, _ in parts)
        if covered <= 0:
            return None
        # Re-based on the weight actually covered, so a constituent missing a
        # figure dilutes nothing — it simply does not vote.
        return sum(w * v for w, v in parts) / covered

    def weighted_median(key: str) -> float | None:
        parts: list[tuple[float, float]] = []
        for pick in picks:
            value = (category_medians.get(pick.kategori) or {}).get(key)
            if value is not None:
                parts.append((pick.agirlik_pct, float(value)))
        covered = sum(w for w, _ in parts)
        if covered <= 0:
            return None
        return sum(w * v for w, v in parts) / covered

    return MixProfile(
        volatilite_ust_sinir=weighted("vol_1y_pct"),
        en_derin_dusus_ust_sinir=weighted("max_dd_1y_pct"),
        reel_getiri_1y=weighted("reel_getiri_1y"),
        mevduat_farki_1y=weighted("mevduat_farki_1y"),
        medyan_reel_getiri_1y=weighted_median("reel_getiri_1y"),
        medyan_mevduat_farki_1y=weighted_median("mevduat_farki_1y"),
        kapsanan_agirlik=total,
    )


def category_medians(funds: list[dict[str, Any]]) -> dict[str, dict[str, float | None]]:
    """Median real return and deposit gap per category, over the whole universe.

    Medians rather than means, and over EVERY member rather than the eligible
    pool: this is the figure the allocation alone would have earned, and it is
    only useful as a comparison if the selection floors have not already been
    applied to it.
    """

    def median(values: list[float]) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        middle = len(ordered) // 2
        if len(ordered) % 2:
            return ordered[middle]
        return (ordered[middle - 1] + ordered[middle]) / 2.0

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in funds:
        category = row.get("kategori")
        if category in CATEGORY_ROLES:
            grouped.setdefault(str(category), []).append(row)

    return {
        category: {
            "reel_getiri_1y": median([v for v in (_num(r.get("reel_getiri_1y")) for r in rows) if v is not None]),
            "mevduat_farki_1y": median([v for v in (_num(r.get("mevduat_farki_1y")) for r in rows) if v is not None]),
        }
        for category, rows in grouped.items()
    }
