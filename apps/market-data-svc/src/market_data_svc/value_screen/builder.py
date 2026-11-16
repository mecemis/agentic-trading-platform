"""Running the screen: factors, cohorts, scores, gates, verdict.

The order matters and is not arbitrary.

Factors are computed for every company first, because a z-score needs the whole
cohort before any single company can be scored. Then cohorts are formed, then
each factor is standardised inside its cohort, then blocks are averaged, then the
composite is weighted — and only then are gates applied.

**Gates come last, and companies that fail them are still stored.** Removing them
before standardising would change the cohort's mean and deviation, so a
company's score would depend on which other companies happened to be liquid that
day. And storing the failures is what makes "why isn't X on the list" answerable.

**The safety gate reads a z-score, so it cannot be applied before scoring.** That
is the reason gates take the safety block as an argument rather than recomputing
anything.

**A listed line that is not the company's ordinary shares never reaches the
cohort either.** SEC keys facts to a filer, so a preferred series or a note
inherits the whole income statement against its own much smaller market value
and reads as spectacularly cheap. The first US run's top five were exactly that.

**A company reporting in a currency the price is not quoted in never reaches the
cohort at all.** 329 US-listed filers report in CNY, JPY, EUR and others, while
the screener's market capitalisation is always dollars. Dividing one by the other
inflates every yield by the exchange rate, and the first run of this screen put
Orix at a 996% earnings yield and filled the entire top of the list with Chinese
ADRs — confident, wrong, and ranked first. Until an FX source is wired these
companies are recorded as excluded rather than scored: a gap is recoverable, a
wrong number at the top of a recommendation list is not.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from market_data_svc.value_screen import factors, gates, instruments, outcomes, repository, scoring
from platform_observability import get_logger

logger = get_logger(__name__)

#: Verdict thresholds. "Cheap" alone is not a recommendation — the cheapest
#: decile of any market is full of companies that are cheap because they are
#: failing — so a name only reads as undervalued when the balance sheet and the
#: business quality do not contradict the price.
UNDERVALUED_VALUE_Z = 1.0
UNDERVALUED_MIN_SAFETY_Z = 0.0
UNDERVALUED_MIN_QUALITY_Z = -0.5

#: The currency each market's prices and market capitalisations are quoted in.
#: A company whose statements are in anything else cannot be paired with them.
MARKET_CURRENCY: dict[str, str] = {"bist": "TRY", "us": "USD"}


def _as_float(value: Any) -> float | None:
    return None if value is None else float(value)


def as_floats(figures: dict[str, Any]) -> dict[str, Any]:
    """Coerce a stored row's NUMERIC columns once, at the boundary.

    Postgres NUMERIC arrives as ``Decimal``, and Decimal will not add to a float
    — so a single un-coerced column raises deep inside the factor arithmetic
    instead of at the read. Converting the whole row here means every factor
    downstream can assume floats.
    """
    return {key: float(value) if isinstance(value, Decimal) else value for key, value in figures.items()}


def build_rows(
    *,
    market: str,
    as_of: date,
    fundamentals: dict[str, dict[str, Any]],
    profiles: dict[str, dict[str, Any]],
    prices: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """One screen run, from raw inputs to stored rows."""
    rows: dict[str, dict[str, Any]] = {}
    quoted_in = MARKET_CURRENCY.get(market, "USD")

    for symbol, stored in fundamentals.items():
        figures = as_floats(stored)
        profile = profiles.get(symbol)
        if profile is None:
            # No sector or no size: the company cannot be placed in a cohort, so
            # it cannot be ranked against anything. Skipped rather than ranked
            # against the whole market by default.
            continue

        if not instruments.is_common_equity(profile.get("name")):
            rows[symbol] = _excluded_row(
                market=market,
                as_of=as_of,
                symbol=symbol,
                profile=profile,
                figures=figures,
                reason="not_common_equity",
            )
            continue

        reporting = figures.get("currency") or quoted_in
        if reporting != quoted_in:
            # Recorded, not silently dropped — "why isn't X here" needs an
            # answer — but kept out of every cohort so its uncomparable figures
            # cannot move anyone else's mean.
            rows[symbol] = _excluded_row(
                market=market,
                as_of=as_of,
                symbol=symbol,
                profile=profile,
                figures=figures,
                reason="currency",
            )
            continue
        price_row = prices.get(symbol, {})
        market_cap = _as_float(profile.get("market_cap"))
        last_close = _as_float(price_row.get("last_close"))

        free_float_value: float | None = None
        if market == "bist":
            shares = _as_float(profile.get("free_float_shares"))
            if shares is not None and last_close is not None:
                free_float_value = shares * last_close

        row: dict[str, Any] = {
            "market": market,
            "as_of": as_of,
            "symbol": symbol,
            "name": profile.get("name"),
            "sector": profile.get("sector"),
            "period_end": figures.get("period_end"),
            "available_from": figures.get("available_from"),
            "currency": figures.get("currency"),
            "price": last_close,
            "market_cap": market_cap,
            "enterprise_value": factors.enterprise_value(market_cap, _as_float(figures.get("net_debt"))),
            "f_score": figures.get("f_score"),
            "fx_position_to_equity": factors.fx_position_to_equity(figures),
            "_dollar_volume": _as_float(profile.get("dollar_volume")),
            "_free_float_value": free_float_value,
            "_figures": figures,
        }
        row.update(factors.value_factors(figures, market_cap=market_cap))
        row.update(factors.quality_factors(figures))
        row.update(factors.safety_factors(figures))
        row.update(
            factors.momentum_factors(
                last_close=last_close,
                close_1m=_as_float(price_row.get("close_1m")),
                close_12m=_as_float(price_row.get("close_12m")),
                ma_200=_as_float(price_row.get("ma_200")),
                high_52w=_as_float(price_row.get("high_52w")),
            )
        )
        rows[symbol] = row

    if not rows:
        return []

    scorable = {symbol: row for symbol, row in rows.items() if not row.get("gate_failures")}
    cohorts = assign_cohorts(scorable)
    _score_cohorts(scorable, cohorts)
    _describe_discount(scorable, cohorts)
    _apply_gates(scorable, market=market)
    _rank(scorable, cohorts)
    _assign_deciles(scorable)

    for row in rows.values():
        row.pop("_figures", None)
        row.pop("_dollar_volume", None)
        row.pop("_free_float_value", None)
    return list(rows.values())


def _excluded_row(
    *,
    market: str,
    as_of: date,
    symbol: str,
    profile: dict[str, Any],
    figures: dict[str, Any],
    reason: str,
) -> dict[str, Any]:
    """A company kept in the record but out of the ranking, with its reason."""
    row: dict[str, Any] = {
        "market": market,
        "as_of": as_of,
        "symbol": symbol,
        "name": profile.get("name"),
        "sector": profile.get("sector"),
        "cohort": "excluded",
        "cohort_size": 0,
        "period_end": figures.get("period_end"),
        "available_from": figures.get("available_from"),
        "currency": figures.get("currency"),
        "price": None,
        "market_cap": _as_float(profile.get("market_cap")),
        "enterprise_value": None,
        "f_score": figures.get("f_score"),
        "fx_position_to_equity": None,
        "passed_gates": False,
        "gate_failures": reason,
        "verdict": "excluded",
        "rank_in_cohort": None,
        "rank_in_market": None,
        "peer_discount_pct": None,
        "implied_upside_pct": None,
        "decile": None,
    }
    for block_factors in factors.BLOCKS.values():
        for name in block_factors:
            row.setdefault(name, None)
    for block in factors.BLOCKS:
        row[f"{block}_z"] = None
    row["composite"] = None
    return row


def assign_cohorts(rows: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """Group companies for standardisation, falling back to the whole market.

    A sector below :data:`scoring.MIN_COHORT_SIZE` produces z-scores that
    describe a handful of companies rather than a distribution, so its members
    are measured against the market instead — and their rows say so, because a
    reader comparing two companies needs to know whether the yardstick was the
    same.
    """
    by_sector: dict[str, list[str]] = defaultdict(list)
    for symbol, row in rows.items():
        sector = row.get("sector") or "__none__"
        by_sector[sector].append(symbol)

    cohorts: dict[str, list[str]] = {}
    fallback: list[str] = []
    for sector, members in by_sector.items():
        if sector != "__none__" and len(members) >= scoring.MIN_COHORT_SIZE:
            cohorts[sector] = members
        else:
            fallback.extend(members)
    if fallback:
        cohorts["market"] = fallback

    for name, members in cohorts.items():
        for symbol in members:
            rows[symbol]["cohort"] = name
            rows[symbol]["cohort_size"] = len(members)
    return cohorts


def _score_cohorts(rows: dict[str, dict[str, Any]], cohorts: dict[str, list[str]]) -> None:
    for members in cohorts.values():
        factor_z: dict[str, dict[str, float]] = {}
        for block_factors in factors.BLOCKS.values():
            for name in block_factors:
                values = {symbol: float(rows[symbol][name]) for symbol in members if rows[symbol].get(name) is not None}
                factor_z[name] = scoring.z_scores(values)

        for symbol in members:
            block_scores: dict[str, float | None] = {}
            for block, block_factors in factors.BLOCKS.items():
                block_scores[block] = scoring.block_score({name: factor_z[name].get(symbol) for name in block_factors})
            for block, score in block_scores.items():
                rows[symbol][f"{block}_z"] = score
            rows[symbol]["composite"] = scoring.composite(block_scores, factors.BLOCK_WEIGHTS)


def _describe_discount(rows: dict[str, dict[str, Any]], cohorts: dict[str, list[str]]) -> None:
    """Say how cheap each company is in money, not in standard deviations.

    Measured against the company's OWN cohort, the same population its z-scores
    were standardised over — a discount to the whole market would mostly measure
    which sector it is in.
    """
    for members in cohorts.values():
        medians = factors.cohort_medians([rows[symbol] for symbol in members])
        for symbol in members:
            discount, upside = factors.peer_discount(rows[symbol], medians)
            rows[symbol]["peer_discount_pct"] = discount
            rows[symbol]["implied_upside_pct"] = upside


def _assign_deciles(rows: dict[str, dict[str, Any]]) -> None:
    """The company's tenth of the market on the day.

    Market-wide rather than per cohort, because the decile exists to join a
    company to the measured base rate in 0075, and that was computed over the
    market. Only companies that passed the gates are bucketed: an excluded name
    is not part of the ranking the base rate describes.
    """
    passing = [
        (symbol, row) for symbol, row in rows.items() if row.get("passed_gates") and row.get("composite") is not None
    ]
    buckets = outcomes.assign_deciles([float(row["composite"]) for _symbol, row in passing])
    for symbol, row in rows.items():
        row["decile"] = None
    if buckets is None:
        return
    for (symbol, _row), bucket in zip(passing, buckets, strict=True):
        rows[symbol]["decile"] = bucket


def _apply_gates(rows: dict[str, dict[str, Any]], *, market: str) -> None:
    for row in rows.values():
        result = gates.evaluate(
            row["_figures"],
            market=market,
            market_cap=row.get("market_cap"),
            free_float_value=row.get("_free_float_value"),
            dollar_volume=row.get("_dollar_volume"),
            safety_z=row.get("safety_z"),
        )
        row["passed_gates"] = result.passed
        row["gate_failures"] = result.reason
        row["verdict"] = _verdict(row, passed=result.passed)


def _verdict(row: dict[str, Any], *, passed: bool) -> str:
    """Cheap, sound and not obviously deteriorating — all three, or neutral."""
    if not passed:
        return "excluded"
    value_z = row.get("value_z")
    safety_z = row.get("safety_z")
    quality_z = row.get("quality_z")
    if value_z is None or value_z < UNDERVALUED_VALUE_Z:
        return "neutral"
    if safety_z is None or safety_z < UNDERVALUED_MIN_SAFETY_Z:
        return "neutral"
    if quality_z is None or quality_z < UNDERVALUED_MIN_QUALITY_Z:
        return "neutral"
    return "undervalued"


def _rank(rows: dict[str, dict[str, Any]], cohorts: dict[str, list[str]]) -> None:
    """Rank among the companies that passed the gates.

    Excluded companies keep their scores but take no rank: a position in a list
    an operator is meant to act on should not be occupied by a name the screen
    has already refused.
    """
    passing = {symbol: row for symbol, row in rows.items() if row.get("passed_gates")}
    market_rank = scoring.rank({symbol: row.get("composite") for symbol, row in passing.items()})
    for symbol, position in market_rank.items():
        rows[symbol]["rank_in_market"] = position

    for members in cohorts.values():
        cohort_rank = scoring.rank(
            {symbol: rows[symbol].get("composite") for symbol in members if rows[symbol].get("passed_gates")}
        )
        for symbol, position in cohort_rank.items():
            rows[symbol]["rank_in_cohort"] = position

    for row in rows.values():
        row.setdefault("rank_in_market", None)
        row.setdefault("rank_in_cohort", None)


async def run(session: Any, *, market: str, as_of: date, now: datetime) -> int:
    """Score one market for one date and store the result."""
    fundamentals = await repository.latest_fundamentals(session, market=market, as_of=as_of)
    if market == "bist":
        profiles = await repository.bist_profiles(session)
        prices = await repository.bist_prices(session, as_of=as_of)
    else:
        profiles = await repository.us_profiles(session)
        prices = await repository.us_prices(session, as_of=as_of)

    rows = build_rows(
        market=market,
        as_of=as_of,
        fundamentals=fundamentals,
        profiles=profiles,
        prices=prices,
    )
    written = await repository.upsert_scores(session, rows, now=now)
    logger.info(
        "value_screen_scored",
        market=market,
        as_of=str(as_of),
        companies=written,
        passing=sum(1 for row in rows if row["passed_gates"]),
        undervalued=sum(1 for row in rows if row["verdict"] == "undervalued"),
    )
    return written
