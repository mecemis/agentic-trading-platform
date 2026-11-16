"""The factors a company is ranked on, and which direction is good.

Every factor here is oriented so that **higher is better**. That is not
cosmetic: the scoring pass averages z-scores inside a block, and one factor
pointing the wrong way silently cancels the others instead of failing.

Value is expressed as YIELDS rather than multiples — earnings over price, not
price over earnings. Three reasons, all of which have bitten real screens:

* A loss-making company has a negative earnings yield, which sorts where it
  belongs. Its P/E is negative too, which sorts it among the CHEAPEST names.
* A company with earnings near zero has a near-infinite P/E and a near-zero
  yield. The yield is the well-behaved one.
* Yields are averageable. Multiples are not: the mean of a P/E of 5 and a P/E of
  100 is not the multiple of the pair.

The value block deliberately uses five different denominators. A single multiple
is fragile — one-off items move earnings, capital structure moves book value,
and every sector has a measure it flatters. Five disagreeing measures average
into something that is hard to be wrong about in one direction.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from market_data_svc.fundamental_metrics.derive import divide

#: Block -> factor names. The composite is a weighted average of block scores,
#: so a block with many factors does not out-vote one with few.
BLOCKS: dict[str, tuple[str, ...]] = {
    "value": ("earnings_yield", "ebitda_to_ev", "book_to_price", "sales_to_ev", "fcf_yield"),
    "quality": ("gross_profit_to_assets", "roe", "roa", "accruals_inverted"),
    "safety": ("net_debt_to_ebitda_inverted", "interest_cover", "current_ratio", "f_score"),
    "momentum": ("momentum_12_1", "above_200d", "high_52w_proximity"),
}

#: Starting weights. Value dominates because that is what the screen is for;
#: safety is heavy because the cheapest decile is always full of companies that
#: are cheap for a reason. To be calibrated in V6 against scored forecasts —
#: these are a prior, not a finding.
BLOCK_WEIGHTS: dict[str, float] = {
    "value": 0.40,
    "quality": 0.25,
    "safety": 0.20,
    "momentum": 0.15,
}


def enterprise_value(market_cap: float | None, net_debt: float | None) -> float | None:
    """Market capitalisation plus net debt.

    ``None`` when either half is missing rather than falling back to market cap
    alone: a company whose debt is unknown is not a company with no debt, and
    treating it as one makes the most leveraged names look the cheapest on every
    EV-based measure.
    """
    if market_cap is None or net_debt is None:
        return None
    return market_cap + net_debt


def value_factors(figures: Mapping[str, Any], *, market_cap: float | None) -> dict[str, float | None]:
    """The five yields. Higher is cheaper."""
    ev = enterprise_value(market_cap, figures.get("net_debt"))
    return {
        "earnings_yield": divide(figures.get("net_income"), market_cap),
        # EV can legitimately be negative for a company holding more cash than
        # its market value — rare, and the ratio's sign stops meaning anything
        # there, so a non-positive denominator yields nothing.
        "ebitda_to_ev": divide(figures.get("ebitda"), ev),
        "book_to_price": divide(figures.get("equity"), market_cap),
        "sales_to_ev": divide(figures.get("revenue"), ev),
        "fcf_yield": divide(figures.get("free_cash_flow"), market_cap),
    }


def quality_factors(figures: Mapping[str, Any]) -> dict[str, float | None]:
    """Already computed in 0072; re-oriented so higher is better."""
    accruals = figures.get("accruals")
    return {
        "gross_profit_to_assets": _as_float(figures.get("gross_profit_to_assets")),
        "roe": _as_float(figures.get("roe")),
        "roa": _as_float(figures.get("roa")),
        # Accruals measure profit that has not become cash: low is good.
        "accruals_inverted": None if accruals is None else -float(accruals),
    }


def safety_factors(figures: Mapping[str, Any]) -> dict[str, float | None]:
    leverage = figures.get("net_debt_to_ebitda")
    f_score = figures.get("f_score")
    return {
        # Less leverage is safer, so the ratio is negated. A company with net
        # CASH scores positively here, which is correct.
        "net_debt_to_ebitda_inverted": None if leverage is None else -float(leverage),
        "interest_cover": _as_float(figures.get("interest_cover")),
        "current_ratio": _as_float(figures.get("current_ratio")),
        "f_score": None if f_score is None else float(f_score),
    }


def fx_position_to_equity(figures: Mapping[str, Any]) -> float | None:
    """Net foreign-currency position over equity, for BIST companies.

    Negative means short foreign currency — the exposure that turns a lira
    devaluation into an equity write-off. Reported directly by the source, and
    the single most useful safety number in this market.
    """
    return divide(_as_float(figures.get("fx_net_position")), _as_float(figures.get("equity")))


def momentum_factors(
    *,
    last_close: float | None,
    close_1m: float | None,
    close_12m: float | None,
    ma_200: float | None,
    high_52w: float | None,
) -> dict[str, float | None]:
    """Trend, as a value trap filter rather than as a signal in its own right.

    The 12-1 window skips the most recent month because short-horizon returns
    reverse: including it turns a momentum factor into a mean-reversion factor
    with the sign flipped.

    The reference price for the 12-1 return is the close a month ago, not today,
    so a company that has just fallen 30% does not read as having momentum
    because the fall is excluded from both ends.
    """
    return {
        "momentum_12_1": divide(
            None if close_1m is None or close_12m is None else close_1m - close_12m,
            close_12m,
        ),
        "above_200d": divide(
            None if last_close is None or ma_200 is None else last_close - ma_200,
            ma_200,
        ),
        # 0 at the 52-week high, negative below it. Distance rather than a flag,
        # so "just off the high" and "half the high" are different numbers.
        "high_52w_proximity": divide(
            None if last_close is None or high_52w is None else last_close - high_52w,
            high_52w,
        ),
    }


def _as_float(value: Any) -> float | None:
    return None if value is None else float(value)


#: A value factor needs at least this many peers with a positive median before
#: a discount computed against it means anything. Below that the "median" is a
#: handful of companies and the implied upside is an artefact of who happened
#: to report.
MIN_PEERS_FOR_DISCOUNT = 8

#: How many of the five value measures must agree before a discount is
#: published. Same corroboration rule as the blocks, and for the same reason:
#: one yield is fragile, and a re-rating implied by a single measure would be
#: presented with the confidence of a composite.
MIN_MEASURES_FOR_DISCOUNT = 2


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def cohort_medians(rows: list[dict[str, Any]]) -> dict[str, float]:
    """The median of each value yield across a cohort.

    Only positive medians are returned. A cohort whose median earnings yield is
    zero or negative — a sector of loss-makers — has no valuation to re-rate
    towards, and dividing by it produces a number that looks like an opportunity
    and is a division artefact.
    """
    out: dict[str, float] = {}
    for name in BLOCKS["value"]:
        present = [float(row[name]) for row in rows if row.get(name) is not None and float(row[name]) > 0]
        if len(present) >= MIN_PEERS_FOR_DISCOUNT:
            median = _median(present)
            if median > 0:
                out[name] = median
    return out


def peer_discount(row: dict[str, Any], medians: dict[str, float]) -> tuple[float | None, float | None]:
    """How far below its cohort a company trades, and what closing that is worth.

    Both figures are the MEDIAN across the value measures that could be
    computed, never a single one. Returns ``(discount, implied_upside)``:

    * ``discount`` is negative when the company is cheaper than its peers — it
      is the share of the peer valuation the market is not paying.
    * ``implied_upside`` is what the price would do if the company re-rated to
      the cohort median.

    Neither is a forecast. They are arithmetic on today's multiples: a company
    can trade below its peers indefinitely, and the reason it does is exactly
    what the trap analysis is for. The surface must say so.
    """
    ratios: list[float] = []
    for name, median in medians.items():
        value = row.get(name)
        if value is None:
            continue
        yield_value = float(value)
        if yield_value <= 0:
            # A negative yield is not a discount, it is a loss. Skipping keeps
            # it out of the median rather than letting it read as very cheap.
            continue
        ratios.append(yield_value / median)

    if len(ratios) < MIN_MEASURES_FOR_DISCOUNT:
        return None, None

    # A company on twice its cohort's yield trades at half its valuation.
    ratio = _median(ratios)
    if ratio <= 0:
        return None, None
    discount = 1.0 / ratio - 1.0
    upside = ratio - 1.0
    return discount, upside
