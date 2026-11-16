"""Turning the screen's numbers into findings a non-analyst can act on.

The operator's report was that the ranking is correct and unreadable: they can
see "value z +1.84" and cannot tell whether that is a bargain or a warning. A
detail page full of more numbers would not have fixed that. So the explaining
happens HERE, server-side, as structured findings — each one a sentence about a
specific figure, with a direction and the figure that produced it.

Three rules keep this from becoming a horoscope.

**Every finding names its number.** A sentence with no figure behind it is an
opinion, and this platform has an AI layer for opinions. The figure travels with
the sentence so a reader can check it and a translator cannot drift from it.

**Findings are generated from thresholds, not from the composite.** "It ranks
highly" is not a finding — the operator can already see the rank. What they
cannot see is that the margin has fallen for four straight periods.

**A missing input produces no finding at all.** Not a neutral one. A screen that
says "leverage is unremarkable" about a company that never reported its debt has
told the reader something false, and quietly.

Sentences are keys, not prose: the surface renders them through the locale
catalogs, so the same finding reads in Turkish or English without this module
knowing either.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

#: A finding's direction. Drives colour and ordering on the page; it is about
#: the COMPANY, not about whether to buy it.
GOOD = "good"
BAD = "bad"
NEUTRAL = "neutral"

#: Below this the margin trend is called a decline rather than noise. Margins
#: wobble a point either way every quarter.
MARGIN_TREND_PCT = 0.02

#: Net debt above this multiple of EBITDA is the level at which refinancing
#: starts to drive the equity story rather than the business.
LEVERAGE_HEAVY = 3.0
LEVERAGE_LIGHT = 1.0

#: Interest cover below this means the operating profit barely services the
#: debt; above it the debt is comfortably carried.
COVER_THIN = 3.0
COVER_STRONG = 8.0

#: Piotroski bands. 7+ is a company passing nearly every check; below 4 is one
#: failing most of them.
F_SCORE_STRONG = 7
F_SCORE_WEAK = 4

#: How much of reported profit turns into operating cash before the quality of
#: the earnings is worth commenting on either way.
CASH_CONVERSION_GOOD = 0.9
CASH_CONVERSION_POOR = 0.5

#: A net foreign-currency position beyond this share of equity is the exposure
#: that turns a lira devaluation into an equity write-off. Turkish-specific and
#: the single most useful safety number in that market.
FX_EXPOSURE_HEAVY = 0.30


@dataclass(frozen=True)
class Finding:
    """One plain statement about the company, and the figure behind it."""

    key: str
    direction: str
    #: Interpolated into the sentence by the surface. Values are already in the
    #: units the sentence expects — shares as fractions, multiples as multiples.
    values: dict[str, float | int | str]


def _f(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def valuation_findings(row: Mapping[str, Any]) -> list[Finding]:
    """How cheap, and on what."""
    out: list[Finding] = []
    discount = _f(row.get("peer_discount_pct"))
    upside = _f(row.get("implied_upside_pct"))
    if discount is not None and upside is not None:
        out.append(
            Finding(
                key="discount" if discount < 0 else "premium",
                direction=GOOD if discount < 0 else NEUTRAL,
                values={"discount": abs(discount), "upside": upside},
            )
        )

    earnings_yield = _f(row.get("earnings_yield"))
    if earnings_yield is not None and earnings_yield > 0:
        # Expressed as the payback the price implies, which is the form most
        # people reason in: "it earns its price back in N years".
        out.append(
            Finding(
                key="earnings_yield",
                direction=NEUTRAL,
                values={"yield": earnings_yield, "years": 1.0 / earnings_yield},
            )
        )

    fcf = _f(row.get("fcf_yield"))
    if fcf is not None:
        out.append(
            Finding(
                key="fcf_positive" if fcf > 0 else "fcf_negative",
                direction=GOOD if fcf > 0 else BAD,
                values={"yield": abs(fcf)},
            )
        )
    return out


def quality_findings(row: Mapping[str, Any], history: Sequence[Mapping[str, Any]]) -> list[Finding]:
    """Whether the business is getting better or worse.

    The margin trend is the reason this section exists: a single snapshot cannot
    distinguish a cheap company from a deteriorating one, and the deterioration
    is what the price is usually telling you about.
    """
    out: list[Finding] = []

    roe = _f(row.get("roe"))
    if roe is not None:
        out.append(
            Finding(
                key="roe_strong" if roe >= 0.15 else "roe_weak" if roe < 0.05 else "roe_ordinary",
                direction=GOOD if roe >= 0.15 else BAD if roe < 0.05 else NEUTRAL,
                values={"roe": roe},
            )
        )

    margins = [
        _f(period.get("operating_margin")) for period in history if _f(period.get("operating_margin")) is not None
    ]
    # history arrives newest-first
    if len(margins) >= 4:
        latest = margins[0]
        older = margins[3]
        if latest is not None and older is not None:
            change = latest - older
            if abs(change) >= MARGIN_TREND_PCT:
                out.append(
                    Finding(
                        key="margin_rising" if change > 0 else "margin_falling",
                        direction=GOOD if change > 0 else BAD,
                        values={"from": older, "to": latest, "periods": len(margins[:4])},
                    )
                )

    net_income = _f(row.get("net_income"))
    cash_flow = _f(row.get("operating_cash_flow"))
    if net_income is not None and cash_flow is not None and net_income > 0:
        conversion = cash_flow / net_income
        if conversion >= CASH_CONVERSION_GOOD:
            out.append(Finding(key="cash_backed", direction=GOOD, values={"conversion": conversion}))
        elif conversion < CASH_CONVERSION_POOR:
            out.append(Finding(key="cash_thin", direction=BAD, values={"conversion": conversion}))
    return out


def safety_findings(row: Mapping[str, Any]) -> list[Finding]:
    """Whether the balance sheet can survive being wrong."""
    out: list[Finding] = []

    leverage = _f(row.get("net_debt_to_ebitda_inverted"))
    if leverage is not None:
        # Stored negated so higher is better; undo it to speak plainly.
        multiple = -leverage
        if multiple >= LEVERAGE_HEAVY:
            out.append(Finding(key="leverage_heavy", direction=BAD, values={"multiple": multiple}))
        elif multiple <= 0:
            out.append(Finding(key="net_cash", direction=GOOD, values={"multiple": abs(multiple)}))
        elif multiple <= LEVERAGE_LIGHT:
            out.append(Finding(key="leverage_light", direction=GOOD, values={"multiple": multiple}))

    cover = _f(row.get("interest_cover"))
    if cover is not None:
        if cover < COVER_THIN:
            out.append(Finding(key="cover_thin", direction=BAD, values={"cover": cover}))
        elif cover >= COVER_STRONG:
            out.append(Finding(key="cover_strong", direction=GOOD, values={"cover": cover}))

    f_score = row.get("f_score")
    if f_score is not None:
        score = int(f_score)
        out.append(
            Finding(
                key="fscore_strong"
                if score >= F_SCORE_STRONG
                else "fscore_weak"
                if score < F_SCORE_WEAK
                else "fscore_ordinary",
                direction=GOOD if score >= F_SCORE_STRONG else BAD if score < F_SCORE_WEAK else NEUTRAL,
                values={"score": score},
            )
        )

    fx = _f(row.get("fx_position_to_equity"))
    if fx is not None and fx < -FX_EXPOSURE_HEAVY:
        # Negative means short foreign currency: a devaluation hits equity.
        out.append(Finding(key="fx_short", direction=BAD, values={"share": abs(fx)}))
    return out


def momentum_findings(row: Mapping[str, Any]) -> list[Finding]:
    """What the price has been doing while all this was true.

    Momentum is here as a value-trap check, not as a signal: a company that is
    cheap and still falling is a different proposition from one the market has
    started to re-rate, and the page should say which.
    """
    out: list[Finding] = []
    above = _f(row.get("above_200d"))
    if above is not None:
        out.append(
            Finding(
                key="above_trend" if above > 0 else "below_trend",
                direction=GOOD if above > 0 else BAD,
                values={"distance": abs(above)},
            )
        )
    off_high = _f(row.get("high_52w_proximity"))
    if off_high is not None and off_high < -0.25:
        out.append(Finding(key="far_off_high", direction=NEUTRAL, values={"distance": abs(off_high)}))
    return out


def gate_findings(row: Mapping[str, Any]) -> list[Finding]:
    """Why the screen refused it, if it did. Always the last word on a page."""
    failures = (row.get("gate_failures") or "").split(",")
    return [Finding(key=f"gate_{name}", direction=BAD, values={}) for name in failures if name]


def build(row: Mapping[str, Any], history: Sequence[Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Every finding, grouped the way the page reads them."""
    groups = {
        "valuation": valuation_findings(row),
        "quality": quality_findings(row, history),
        "safety": safety_findings(row),
        "momentum": momentum_findings(row),
        "gates": gate_findings(row),
    }
    return {
        name: [{"key": f.key, "direction": f.direction, "values": f.values} for f in findings]
        for name, findings in groups.items()
    }
