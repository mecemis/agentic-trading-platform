"""Runs the measurements over the stored series and persists them.

Two passes, in this order, because the second needs the first:

1. **Peers.** Every fund's monthly returns, and from those the median month for
   each category. A fund's consistency is measured against the category it is
   actually in, so the medians have to exist before any single fund is scored.
2. **Funds.** Trend, risk, flow and consistency per fund, in batches.

Batching is not a micro-optimisation. Three years of the daily table is roughly
1.5M rows across 2064 funds; pulling it into one list to group in Python is
hundreds of megabytes held for the length of the cycle, in a service that also
ingests live market data. Funds are processed a few hundred at a time and the
rows are released as they go.

The risk-free rate comes from the stored deposit benchmark rather than a
constant, because it is not one: it was 3.85% over one month and 40.01% over
twelve, and it is absent entirely for the longer windows.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from market_data_svc.tefas_funds import analytics, repository
from market_data_svc.tefas_funds.analytics import Session
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

#: Trailing sessions per window. Turkish markets run ~252 a year.
_ONE_WEEK = 6
_ONE_MONTH = 22
_THREE_MONTHS = 66
_ONE_YEAR = 252
_THREE_YEARS = 756

#: The window the Sharpe ratio's risk-free rate is read from. Twelve, because
#: the ratio is annualised and the deposit benchmark is absent for the longer
#: windows anyway.
RISK_FREE_PERIOD_MONTHS = 12

#: Months of history the consistency count looks back over.
_CONSISTENCY_MONTHS = 24

#: Funds per batch. Small enough that three years of their rows is a few tens of
#: megabytes, large enough that the query count stays in single digits.
_BATCH = 250

#: A category needs more than a handful of members before its median describes
#: anything. Below this the consistency count is left unmeasured rather than
#: computed against two peers.
_MIN_CATEGORY_MEMBERS = 5


def _sessions_from_rows(rows: list[dict[str, Any]]) -> dict[str, list[Session]]:
    """Group ordered rows into a per-fund series, oldest first."""
    grouped: dict[str, list[Session]] = {}
    for row in rows:
        grouped.setdefault(str(row["fon_kodu"]), []).append(
            Session(
                tarih=row["tarih"],
                fiyat=float(row["fiyat"]) if row["fiyat"] is not None else None,
                pay_adedi=float(row["pay_adedi"]) if row["pay_adedi"] is not None else None,
                portfoy_buyukluk=(float(row["portfoy_buyukluk"]) if row["portfoy_buyukluk"] is not None else None),
                yatirimci_sayisi=row["yatirimci_sayisi"],
            )
        )
    return grouped


def category_medians(
    monthly_by_fund: dict[str, dict[date, float]], category_of: dict[str, str | None]
) -> dict[str, dict[date, float]]:
    """The median month for each category, from its own members.

    A category with too few members is dropped entirely rather than given a
    median of two funds — "beat its peers" has to mean something.
    """
    gathered: dict[str, dict[date, list[float]]] = {}
    for fon_kodu, months in monthly_by_fund.items():
        category = category_of.get(fon_kodu)
        if not category:
            continue
        bucket = gathered.setdefault(category, {})
        for month, value in months.items():
            bucket.setdefault(month, []).append(value)

    out: dict[str, dict[date, float]] = {}
    for category, by_month in gathered.items():
        medians: dict[date, float] = {}
        for month, values in by_month.items():
            if len(values) < _MIN_CATEGORY_MEMBERS:
                continue
            middle = analytics.median(values)
            if middle is not None:
                medians[month] = middle
        if medians:
            out[category] = medians
    return out


def measure_fund(
    sessions: list[Session],
    *,
    fon_kodu: str,
    as_of: date,
    risk_free_1y: float | None,
    peer_medians: dict[date, float],
    split_days: set[date],
    now: datetime,
) -> dict[str, Any]:
    """Everything derivable from one fund's own series.

    ``split_days`` is supplied rather than derived here because the scan that
    finds them runs over the full history, which is deeper than the slice these
    metrics read.
    """

    year = analytics.window(sessions, sessions_back=_ONE_YEAR)
    three_years = analytics.window(sessions, sessions_back=_THREE_YEARS)
    last_price = next((s.fiyat for s in reversed(sessions) if s.fiyat), None)

    ma50 = analytics.moving_average(sessions, 50)
    ma200 = analytics.moving_average(sessions, 200)

    # The same trend test on a series restated in units of a deposit account.
    # The nominal label is what a chart shows; this one is what it means, and
    # for 220 funds the two disagree outright.
    if risk_free_1y is None:
        trend_nakit = None
    else:
        deflated = analytics.deflate_by_cash(sessions, annual_rate_pct=risk_free_1y)
        trend_nakit = analytics.trend_label(
            next((s.fiyat for s in reversed(deflated) if s.fiyat), None),
            analytics.moving_average(deflated, 50),
            analytics.moving_average(deflated, 200),
        )

    week_flow = analytics.net_flow(analytics.window(sessions, sessions_back=_ONE_WEEK), splits=split_days)
    month_flow = analytics.net_flow(analytics.window(sessions, sessions_back=_ONE_MONTH), splits=split_days)
    quarter_flow = analytics.net_flow(analytics.window(sessions, sessions_back=_THREE_MONTHS), splits=split_days)

    fund_months = analytics.monthly_returns(sessions)
    beaten, denominator = analytics.months_beating_peers(fund_months, peer_medians, limit=_CONSISTENCY_MONTHS)

    payload = {
        "fon_kodu": fon_kodu,
        "as_of": as_of,
        "seans_sayisi": len(sessions),
        "ilk_seans": sessions[0].tarih if sessions else None,
        "son_seans": sessions[-1].tarih if sessions else None,
        "ma50": ma50,
        "ma200": ma200,
        "ma50_uzaklik_pct": ((last_price / ma50 - 1.0) * 100.0) if last_price and ma50 else None,
        "ma200_uzaklik_pct": ((last_price / ma200 - 1.0) * 100.0) if last_price and ma200 else None,
        "trend": analytics.trend_label(last_price, ma50, ma200),
        "trend_nakit": trend_nakit,
        "vol_1y_pct": analytics.annualised_volatility(analytics.daily_returns(year)),
        "max_dd_1y_pct": analytics.max_drawdown(year),
        "max_dd_3y_pct": analytics.max_drawdown(three_years),
        "sharpe_1y": analytics.sharpe(year, risk_free_pct=risk_free_1y),
        "sortino_1y": analytics.sortino(year, risk_free_pct=risk_free_1y),
        "calmar_1y": analytics.calmar(year),
        "net_akis_1h": week_flow.net_akis,
        "net_akis_1a": month_flow.net_akis,
        "net_akis_3a": quarter_flow.net_akis,
        "net_akis_1a_pct": month_flow.yuzde,
        "yatirimci_degisim_1a": month_flow.yatirimci_degisim,
        "akis_bolunme_var": quarter_flow.bolunme_var,
        # Rank is assigned across the category once every fund is measured, so
        # it cannot be filled in here.
        "kategori_sira_1y": None,
        "kategori_fon_sayisi": None,
        "kategori_yenilen_ay": beaten if denominator else None,
        "kategori_ay_sayisi": denominator or None,
        "ingested_at": now,
    }
    return payload


def assign_category_ranks(
    rows: list[dict[str, Any]], *, one_year_return: dict[str, float | None], category_of: dict[str, str | None]
) -> None:
    """Rank each fund inside its own category on one-year return, in place.

    A fund with no one-year figure is left unranked rather than placed last: it
    did not come last, it did not run. It is also excluded from the denominator,
    so "18th of 199" counts only funds that could be compared.
    """
    members: dict[str, list[tuple[float, str]]] = {}
    for row in rows:
        code = str(row["fon_kodu"])
        category = category_of.get(code)
        value = one_year_return.get(code)
        if not category or value is None:
            continue
        members.setdefault(category, []).append((value, code))

    placement: dict[str, tuple[int, int]] = {}
    for ranked in members.values():
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        for position, (_, code) in enumerate(ranked, start=1):
            placement[code] = (position, len(ranked))

    for row in rows:
        found = placement.get(str(row["fon_kodu"]))
        if found is not None:
            row["kategori_sira_1y"], row["kategori_fon_sayisi"] = found


async def rebuild(*, as_of: date, now: datetime) -> dict[str, Any]:
    """Measure every fund and persist the result. Returns per-pass counts."""
    async with get_session() as session:
        identity = await repository.fetch_fund_identity(session)
        risk_free_1y = await repository.fetch_risk_free_rate(session, periyod=RISK_FREE_PERIOD_MONTHS)
        one_year_return = await repository.fetch_one_year_returns(session)
        monthly_by_fund = await repository.fetch_monthly_returns(session, months=_CONSISTENCY_MONTHS + 2, as_of=as_of)
        # Scanned over the whole history in SQL rather than over the three-year
        # slice the metrics load, so a split older than the metric window is
        # still on record — TKM's 10,000-for-1 in 2022 falls outside it.
        scanned = await repository.scan_splits(
            session,
            price_move=analytics.SPLIT_PRICE_MOVE,
            aum_tolerance=analytics.SPLIT_AUM_TOLERANCE,
        )

    splits_by_fund: dict[str, set[date]] = {}
    split_rows: list[dict[str, Any]] = []
    for scan in scanned:
        code = str(scan["fon_kodu"])
        splits_by_fund.setdefault(code, set()).add(scan["tarih"])
        split_rows.append({**scan, "fon_kodu": code, "tespit_edildi": now})

    category_of = {code: row["kategori"] for code, row in identity.items()}
    medians = category_medians(monthly_by_fund, category_of)
    if risk_free_1y is None:
        logger.warning("fund_analytics_no_risk_free_rate", detail="sharpe_and_sortino_left_null")

    codes = sorted(identity)
    measured: list[dict[str, Any]] = []

    for start in range(0, len(codes), _BATCH):
        batch = codes[start : start + _BATCH]
        async with get_session() as session:
            rows = await repository.fetch_daily_series(session, fund_codes=batch, sessions_back=_THREE_YEARS)
        for fon_kodu, sessions in _sessions_from_rows(rows).items():
            if not sessions:
                continue
            peer = medians.get(category_of.get(fon_kodu) or "", {})
            measured.append(
                measure_fund(
                    sessions,
                    fon_kodu=fon_kodu,
                    as_of=as_of,
                    risk_free_1y=risk_free_1y,
                    peer_medians=peer,
                    split_days=splits_by_fund.get(fon_kodu, set()),
                    now=now,
                )
            )

    assign_category_ranks(measured, one_year_return=one_year_return, category_of=category_of)

    async with get_session() as session:
        written = await repository.upsert_analytics(session, measured)
        splits_written = await repository.upsert_splits(session, split_rows)

    logger.info(
        "fund_analytics_rebuilt",
        funds=written,
        splits=splits_written,
        categories=len(medians),
        risk_free_1y=risk_free_1y,
        with_sharpe=sum(1 for r in measured if r["sharpe_1y"] is not None),
        with_trend=sum(1 for r in measured if r["trend"] is not None),
        flow_blocked_by_split=sum(1 for r in measured if r["akis_bolunme_var"]),
    )
    return {"funds": written, "splits": splits_written, "categories": len(medians)}
