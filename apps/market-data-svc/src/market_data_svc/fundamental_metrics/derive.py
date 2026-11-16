"""Turning raw statement figures into the comparable numbers a screen ranks on.

Everything here is pure: dictionaries in, dictionaries out, no database and no
market. The two ingests hand it the same shape — a role-to-value mapping for a
period, plus the same for the year before — and get back the ratios and the
Piotroski score.

Two rules run through all of it.

**A missing input yields None, never zero.** Zero is a number a ranking believes:
a company with zero equity is infinitely expensive on price-to-book, and one
with zero debt is perfectly safe. Both are conclusions drawn from an absence.
Every helper here refuses to invent one.

**A ratio with a non-positive denominator is None, not a large number.** Return
on equity is undefined for a company with negative equity, not spectacular; net
debt to EBITDA is undefined for a loss-maker, not zero. These are exactly the
companies a value screen surfaces, so getting it wrong is not an edge case.
"""

from __future__ import annotations

from collections.abc import Mapping

#: Roles a caller may hand in. Named here so a typo in a mapping module is a
#: missing key at the boundary rather than a silent NULL in the output.
FLOW_ROLES: frozenset[str] = frozenset(
    {
        "revenue",
        "gross_profit",
        "operating_income",
        "net_income",
        "depreciation_amortisation",
        "interest_expense",
        "operating_cash_flow",
        "capex",
        "free_cash_flow",
    }
)

STOCK_ROLES: frozenset[str] = frozenset(
    {
        "assets",
        "assets_current",
        "liabilities_current",
        "equity",
        "cash",
        "inventory",
        "debt_current",
        "debt_long_term",
        "debt_total",
        "shares_outstanding",
        "paid_in_capital",
        "fx_net_position",
    }
)


def divide(numerator: float | None, denominator: float | None, *, positive_only: bool = True) -> float | None:
    """``numerator / denominator``, or ``None`` where the answer is undefined.

    ``positive_only`` is the default because most denominators here are sizes —
    assets, equity, revenue — and a negative one makes the ratio's sign
    meaningless rather than merely negative. Set it False for a signed
    denominator that a caller has decided it can interpret.
    """
    if numerator is None or denominator is None:
        return None
    if denominator == 0:
        return None
    if positive_only and denominator < 0:
        return None
    return numerator / denominator


def _sum(values: list[float | None]) -> float | None:
    """Sum, or ``None`` if any part is missing.

    A partial sum is the trap this exists to avoid: total debt built from the
    long-term figure alone is not "debt with a gap", it is a company that looks
    less indebted than it is.
    """
    if any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)


def derive_totals(figures: Mapping[str, float | None]) -> dict[str, float | None]:
    """Fill in the quantities that are definitions rather than measurements."""
    out = dict(figures)

    if out.get("debt_total") is None:
        out["debt_total"] = _sum([out.get("debt_current"), out.get("debt_long_term")])

    # EBITDA as operating profit before the non-cash charge, not as a separate
    # reported line — nobody reports it, and reconstructing it from net income
    # would fold in tax and financing, which is the thing EBITDA excludes.
    if out.get("ebitda") is None:
        operating = out.get("operating_income")
        da = out.get("depreciation_amortisation")
        if operating is not None:
            # D&A is reported as a positive charge; absent, EBITDA falls back to
            # operating profit rather than to nothing, and the ratio built on it
            # is conservative (smaller EBITDA, higher leverage) rather than
            # flattering.
            out["ebitda"] = operating + (abs(da) if da is not None else 0.0)

    if out.get("free_cash_flow") is None:
        cfo = out.get("operating_cash_flow")
        capex = out.get("capex")
        if cfo is not None and capex is not None:
            # Capex is a payment, reported positive under US GAAP and negative in
            # some cash-flow layouts. Subtracting its magnitude is right in both.
            out["free_cash_flow"] = cfo - abs(capex)

    if out.get("net_debt") is None:
        debt = out.get("debt_total")
        cash = out.get("cash")
        if debt is not None and cash is not None:
            out["net_debt"] = debt - cash

    return out


def derive_ratios(figures: Mapping[str, float | None]) -> dict[str, float | None]:
    """The price-free ratios. Quality and safety; value needs a price."""
    revenue = figures.get("revenue")
    assets = figures.get("assets")
    equity = figures.get("equity")
    net_income = figures.get("net_income")
    cfo = figures.get("operating_cash_flow")

    return {
        "roa": divide(net_income, assets),
        "roe": divide(net_income, equity),
        "gross_margin": divide(figures.get("gross_profit"), revenue),
        "operating_margin": divide(figures.get("operating_income"), revenue),
        "asset_turnover": divide(revenue, assets),
        "current_ratio": divide(figures.get("assets_current"), figures.get("liabilities_current")),
        # Positive accruals mean profit that has not turned into cash. Signed on
        # purpose: the sign is the whole signal.
        "accruals": divide(
            None if net_income is None or cfo is None else net_income - cfo,
            assets,
        ),
        # Novy-Marx: the most durable single quality measure, and it survives the
        # accounting noise that distorts net income under Turkish inflation
        # adjustment.
        "gross_profit_to_assets": divide(figures.get("gross_profit"), assets),
        # Undefined rather than huge for a loss-maker: EBITDA <= 0 makes the
        # ratio meaningless, and these are exactly the companies a value screen
        # keeps surfacing.
        "net_debt_to_ebitda": divide(figures.get("net_debt"), figures.get("ebitda")),
        "interest_cover": divide(
            figures.get("ebitda"),
            None if figures.get("interest_expense") is None else abs(figures["interest_expense"] or 0.0),
        ),
    }


def piotroski_f_score(
    current: Mapping[str, float | None],
    prior: Mapping[str, float | None] | None,
) -> int | None:
    """The nine-point Piotroski score, or ``None`` without a prior year.

    Four of the nine points are year-on-year changes. Scoring those as zero when
    the prior year is missing would mark every newly covered company as
    financially weak and push it out of the screen on a hard gate — a data gap
    reading as a finding. So the whole score is withheld instead.

    A single missing input costs its own point rather than the score: an
    unavailable comparison is not evidence of improvement.
    """
    if prior is None:
        return None

    score = 0

    roa = divide(current.get("net_income"), current.get("assets"))
    prior_roa = divide(prior.get("net_income"), prior.get("assets"))
    cfo = current.get("operating_cash_flow")

    # Profitability
    if roa is not None and roa > 0:
        score += 1
    if cfo is not None and cfo > 0:
        score += 1
    if roa is not None and prior_roa is not None and roa > prior_roa:
        score += 1
    # Cash exceeding accounting profit: earnings that turned into money.
    if cfo is not None and current.get("net_income") is not None and cfo > (current.get("net_income") or 0.0):
        score += 1

    # Leverage, liquidity and dilution
    leverage = divide(current.get("debt_long_term"), current.get("assets"))
    prior_leverage = divide(prior.get("debt_long_term"), prior.get("assets"))
    if leverage is not None and prior_leverage is not None and leverage < prior_leverage:
        score += 1
    current_ratio = divide(current.get("assets_current"), current.get("liabilities_current"))
    prior_current_ratio = divide(prior.get("assets_current"), prior.get("liabilities_current"))
    if current_ratio is not None and prior_current_ratio is not None and current_ratio > prior_current_ratio:
        score += 1
    # No new equity issued. Paid-in capital on the BIST side, share count on the
    # US side; whichever the caller supplied.
    issued_now = (
        current.get("paid_in_capital")
        if current.get("paid_in_capital") is not None
        else current.get("shares_outstanding")
    )
    issued_before = (
        prior.get("paid_in_capital") if prior.get("paid_in_capital") is not None else prior.get("shares_outstanding")
    )
    if issued_now is not None and issued_before is not None and issued_now <= issued_before:
        score += 1

    # Efficiency
    margin = divide(current.get("gross_profit"), current.get("revenue"))
    prior_margin = divide(prior.get("gross_profit"), prior.get("revenue"))
    if margin is not None and prior_margin is not None and margin > prior_margin:
        score += 1
    turnover = divide(current.get("revenue"), current.get("assets"))
    prior_turnover = divide(prior.get("revenue"), prior.get("assets"))
    if turnover is not None and prior_turnover is not None and turnover > prior_turnover:
        score += 1

    return score
