"""Building the comparable fundamentals table from both sources.

Two ingests, two shapes, one output. The market-specific work is turning each
source's own idea of a period into trailing-twelve flows and point-in-time
balances; everything after that is shared and lives in
:mod:`market_data_svc.fundamental_metrics.derive`.

The BIST path differences cumulative columns; the US path assembles durations.
Both then hand the same role-to-value mapping to the same ratio code, which is
the reason a Turkish industrial and an American one can appear in one ranking.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any

from market_data_svc.bist.financials import trailing_twelve as bist_trailing_twelve
from market_data_svc.fundamental_metrics import availability, bist_map, repository, series
from market_data_svc.fundamental_metrics.derive import derive_ratios, derive_totals, piotroski_f_score
from market_data_svc.fundamental_metrics.us_ltm import Duration, latest_instant
from market_data_svc.fundamental_metrics.us_ltm import trailing_twelve as us_trailing_twelve
from market_data_svc.us_fundamentals.concepts import CONCEPTS
from platform_observability import get_logger

logger = get_logger(__name__)

#: Roles the US path fills from SEC tags, in the concept module's priority order.
_US_ROLES = (
    "revenue",
    "gross_profit",
    "operating_income",
    "net_income",
    "depreciation_amortisation",
    "interest_expense",
    "operating_cash_flow",
    "capex",
    "assets",
    "assets_current",
    "liabilities_current",
    "equity",
    "cash",
    "inventory",
    "debt_long_term",
    "debt_current",
    "shares_outstanding",
)

#: Tags whose presence defines a reporting period. Total assets and equity are
#: on every balance sheet, and a balance sheet is what makes a period a period.
#:
#: Driving periods off ANY instant instead — which this did on the first pass —
#: creates a row for every cover-page share count, whose date sits days after
#: the quarter and carries no financials. The newest row per company then became
#: a share count with nothing else in it, and the screen saw revenue for 203 of
#: 3,619 companies instead of nearly all of them.
_PERIOD_DEFINING_TAGS: tuple[str, ...] = (
    "Assets",
    "StockholdersEquity",
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    "Liabilities",
)

#: Roles read as balances rather than flows on the US side.
_US_INSTANT_ROLES = frozenset(
    {
        "assets",
        "assets_current",
        "liabilities_current",
        "equity",
        "cash",
        "inventory",
        "debt_long_term",
        "debt_current",
        "shares_outstanding",
    }
)

_METRIC_COLUMNS = (
    "revenue",
    "gross_profit",
    "operating_income",
    "net_income",
    "depreciation_amortisation",
    "interest_expense",
    "operating_cash_flow",
    "capex",
    "ebitda",
    "free_cash_flow",
    "assets",
    "assets_current",
    "liabilities_current",
    "equity",
    "cash",
    "inventory",
    "debt_total",
    "net_debt",
    "shares_outstanding",
    "paid_in_capital",
    "fx_net_position",
)

#: Units that count share numbers rather than money. Kept whatever the company's
#: reporting currency is, because a share count has no currency.
_COUNT_UNITS: frozenset[str] = frozenset({"shares", "pure"})

_RATIO_COLUMNS = (
    "roa",
    "roe",
    "gross_margin",
    "operating_margin",
    "asset_turnover",
    "current_ratio",
    "accruals",
    "gross_profit_to_assets",
    "net_debt_to_ebitda",
    "interest_cover",
)


def _row(
    *,
    market: str,
    symbol: str,
    period_end: date,
    available_from: date,
    estimated: bool,
    currency: str,
    source: str,
    figures: dict[str, float | None],
    ratios: dict[str, float | None],
    f_score: int | None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "market": market,
        "symbol": symbol,
        "period_end": period_end,
        "available_from": available_from,
        "available_from_estimated": estimated,
        "currency": currency,
        "source": source,
        "f_score": f_score,
    }
    for column in _METRIC_COLUMNS:
        row[column] = figures.get(column)
    for column in _RATIO_COLUMNS:
        row[column] = ratios.get(column)
    return row


def build_bist_rows(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cumulative statement lines to comparable rows, one company at a time.

    Flows are differenced into trailing twelve months by the same function the
    BIST lane already uses; balances are read at the period as they stand.
    Mixing the two up is the error this whole layer exists to prevent — a
    balance treated as a flow is inflated fourfold.
    """
    by_ticker: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for line in lines:
        by_ticker[line["ticker"]].append(line)

    rows: list[dict[str, Any]] = []
    for ticker, company_lines in by_ticker.items():
        # role -> {(year, month): value}
        flows: dict[str, dict[tuple[int, int], float]] = defaultdict(dict)
        stocks: dict[str, dict[tuple[int, int], float]] = defaultdict(dict)
        periods: dict[tuple[int, int], date] = {}
        source = company_lines[0]["grup"]

        for line in company_lines:
            role = bist_map.role_for(line["kalem_kodu"])
            if role is None or line["deger"] is None:
                continue
            key = (line["yil"], line["donem_ay"])
            periods[key] = line["donem"]
            target = flows if bist_map.is_flow(line["kalem_kodu"]) else stocks
            target[role][key] = float(line["deger"])

        ltm = {role: bist_trailing_twelve(values) for role, values in flows.items()}

        by_period: dict[tuple[int, int], dict[str, float | None]] = {}
        for key in periods:
            figures: dict[str, float | None] = {role: values.get(key) for role, values in ltm.items()}
            figures.update({role: values.get(key) for role, values in stocks.items()})
            by_period[key] = derive_totals(figures)

        for key, period_end in sorted(periods.items()):
            figures = by_period[key]
            prior = by_period.get((key[0] - 1, key[1]))
            rows.append(
                _row(
                    market="bist",
                    symbol=ticker,
                    period_end=period_end,
                    available_from=availability.bist_available_from(period_end, donem_ay=key[1]),
                    estimated=True,
                    currency="TRY",
                    source=source,
                    figures=figures,
                    ratios=derive_ratios(figures),
                    f_score=piotroski_f_score(figures, prior),
                )
            )
    return rows


def dominant_currency(facts: list[dict[str, Any]]) -> str:
    """The one currency a company's row is built in.

    329 of the covered companies file in something other than dollars, and
    several file in two: Trip.com reports 546 facts in CNY and 224 in USD, the
    latter a convenience translation of part of the statement. Taking whichever
    unit each tag happened to offer produced a return on equity of 136% — a CNY
    numerator over a USD denominator.

    So one currency is chosen for the whole company and the rest is discarded.
    USD wins ties because a US-listed filer reporting in dollars is directly
    comparable to the rest of the universe; otherwise the currency with the most
    facts wins, and the row records which it was so the scoring pass can convert
    or exclude rather than guess.
    """
    counts: dict[str, int] = defaultdict(int)
    for fact in facts:
        unit = fact["unit"]
        if unit in _COUNT_UNITS or "/" in unit:
            continue
        counts[unit] += 1
    if not counts:
        return "USD"
    best = max(counts.values())
    if counts.get("USD", 0) == best:
        return "USD"
    return max(counts.items(), key=lambda pair: pair[1])[0]


def build_us_rows(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """SEC facts to comparable rows.

    ``available_from`` is the EARLIEST filing that reported the period, because
    that is when a screen would first have had a row for it. It comes from the
    query's ``first_filed``, computed over every restatement before the dedup —
    the surviving row is the newest one, so its own ``filed`` is a year late for
    any period a later report repeats.

    The values in the row are the newest reported, so a row is a current view
    with a first-known date, not a point-in-time snapshot. A true point-in-time
    rebuild passes ``as_of`` to the fact query, which filters on ``filed`` and
    makes both halves consistent by construction.
    """
    by_symbol: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fact in facts:
        by_symbol[fact["symbol"]].append(fact)

    rows: list[dict[str, Any]] = []
    for symbol, company_facts in by_symbol.items():
        currency = dominant_currency(company_facts)
        durations: dict[str, list[Duration]] = defaultdict(list)
        instants: dict[str, dict[date, float]] = defaultdict(dict)
        filed_at: dict[date, date] = {}

        for fact in company_facts:
            if fact["val"] is None:
                continue
            unit = fact["unit"]
            # Share counts keep their own unit; money must all be one currency.
            if unit not in _COUNT_UNITS and unit != currency:
                continue
            value = float(fact["val"])
            end = fact["period_end"]
            if fact["period_start"] is None:
                instants[fact["tag"]][end] = value
            else:
                durations[fact["tag"]].append(Duration(start=fact["period_start"], end=end, val=value))
            first_filed = fact.get("first_filed") or fact["filed"]
            if end not in filed_at or first_filed < filed_at[end]:
                filed_at[end] = first_filed

        period_ends = sorted({end for tag in _PERIOD_DEFINING_TAGS for end in instants.get(tag, {})})
        by_period: dict[date, dict[str, float | None]] = {}

        for period_end in period_ends:
            figures: dict[str, float | None] = {}
            for role in _US_ROLES:
                resolved: float | None = None
                for tag in CONCEPTS.get(role, ()):
                    if role in _US_INSTANT_ROLES:
                        resolved = latest_instant(instants.get(tag, {}), period_end=period_end)
                    else:
                        resolved = us_trailing_twelve(durations.get(tag, []), period_end=period_end)
                    if resolved is not None:
                        break
                figures[role] = resolved
            by_period[period_end] = derive_totals(figures)

        for period_end in period_ends:
            figures = by_period[period_end]
            prior_end = next(
                (candidate for candidate in reversed(period_ends) if 330 <= (period_end - candidate).days <= 400),
                None,
            )
            prior = by_period.get(prior_end) if prior_end else None
            rows.append(
                _row(
                    market="us",
                    symbol=symbol,
                    period_end=period_end,
                    available_from=filed_at.get(period_end, period_end),
                    estimated=False,
                    currency=currency,
                    source="sec",
                    figures=figures,
                    ratios=derive_ratios(figures),
                    f_score=piotroski_f_score(figures, prior),
                )
            )
    return rows


def build_integrity_rows(sessions: dict[str, list[date]], *, market: str) -> list[dict[str, Any]]:
    """Where each symbol's usable price history starts."""
    rows: list[dict[str, Any]] = []
    for symbol, days in sessions.items():
        assessed = series.assess(days)
        if assessed is None:
            continue
        rows.append(
            {
                "market": market,
                "symbol": symbol,
                "usable_from": assessed.usable_from,
                "series_from": assessed.series_from,
                "max_gap_days": assessed.max_gap_days,
                "break_count": assessed.break_count,
            }
        )
    return rows


async def rebuild_bist(session: Any, *, now: datetime, ticker: str | None = None) -> int:
    codes = [*bist_map.FLOW_CODES.keys(), *bist_map.STOCK_CODES.keys()]
    lines = await repository.bist_lines(session, grup=bist_map.SUPPORTED_GROUP, codes=codes, ticker=ticker)
    rows = build_bist_rows(lines)
    written = await repository.upsert_metrics(session, rows, now=now)
    logger.info("fundamentals_bist_rebuilt", lines=len(lines), rows=written)
    return written


#: Companies derived per query. Each is independent, so the batch size trades
#: round trips against peak memory; the store holds 5.9M facts and reading them
#: all at once is gigabytes of Python objects for no benefit.
US_BATCH = 200


async def rebuild_us(session: Any, *, now: datetime, symbol: str | None = None) -> int:
    tags = sorted({tag for role in _US_ROLES for tag in CONCEPTS.get(role, ())})
    symbols = [symbol] if symbol else await repository.us_symbols(session)
    written = 0
    facts_seen = 0
    for start in range(0, len(symbols), US_BATCH):
        batch = symbols[start : start + US_BATCH]
        facts = await repository.us_facts(session, tags=tags, symbols=batch)
        facts_seen += len(facts)
        written += await repository.upsert_metrics(session, build_us_rows(facts), now=now)
    logger.info("fundamentals_us_rebuilt", symbols=len(symbols), facts=facts_seen, rows=written)
    return written


async def rebuild_integrity(session: Any, *, now: datetime) -> int:
    sessions = await repository.sessions_by_symbol(session)
    rows = build_integrity_rows(sessions, market="us")
    written = await repository.upsert_integrity(session, rows, now=now)
    recycled = sum(1 for row in rows if row["break_count"] > 0)
    logger.info("series_integrity_rebuilt", symbols=written, recycled=recycled)
    return written
