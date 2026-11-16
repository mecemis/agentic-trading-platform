"""Compose stored bars + the universe into the two rendered views.

One pass builds both: the sector list and, per sector, its company table. They
share every series they read, and computing them separately would double the
heaviest query in the lane for no gain.

The liquidity floor lives here rather than in the universe filter on purpose.
Market cap says how big a company is; average dollar volume says whether its
price series means anything. A 900M-dollar company trading 200k dollars a day
produces relative-strength numbers that are mostly spread, and it would populate
the top of every ranking without ever having been buyable.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.equity_sectors import logic, repository
from market_data_svc.equity_sectors.sectors import BENCHMARK, SECTORS, TRACKED_ETFS
from platform_observability import get_logger

logger = get_logger(__name__)

#: Calendar days of history loaded. 400 covers a 252-session year plus slack for
#: holidays and the odd halted name.
LOOKBACK_DAYS = 400
#: Minimum average daily dollar volume for a company to be RANKED. Below it the
#: name still exists in the universe and still counts toward its sector's
#: breadth — it is simply not offered as something to look at.
MIN_ADV_USD = 3_000_000.0
#: Companies kept per sector in the stored view. The tail is real but nobody
#: reads position 200, and the payload has to stay a page rather than a dataset.
COMPANIES_PER_SECTOR = 75

SECTORS_VIEW_KEY = "sectors"
#: The board compares performance, so it reads the total-return basis: judging a
#: 3%-yielding utility against a non-payer on price alone flatters the non-payer
#: every quarter.
BOARD_BASIS = "all"


def company_view_key(sector_key: str) -> str:
    return f"companies:{sector_key}"


def _series_by_symbol(rows: list[dict[str, Any]]) -> dict[str, dict[str, list[float]]]:
    """Group flat bar rows into per-symbol close/volume series, date-ordered."""
    closes: dict[str, list[float]] = defaultdict(list)
    volumes: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        closes[row["symbol"]].append(float(row["close"]))
        volumes[row["symbol"]].append(float(row["volume"] or 0))
    return {symbol: {"closes": closes[symbol], "volumes": volumes[symbol]} for symbol in closes}


def _adv_usd(closes: list[float], volumes: list[float], window: int = 20) -> float | None:
    if not closes or not volumes:
        return None
    pairs = [c * v for c, v in zip(closes[-window:], volumes[-window:], strict=False)]
    return logic._median(pairs)


def _sector_payload(read: logic.SectorRead) -> dict[str, Any]:
    return {
        "key": read.key,
        "etf": read.etf,
        "label": read.label,
        "is_theme": read.is_theme,
        "last_close": round(read.last_close, 4),
        "returns": {k: (None if v is None else round(v, 2)) for k, v in read.returns.items()},
        "relative": {k: (None if v is None else round(v, 2)) for k, v in read.relative.items()},
        "breadth": read.breadth,
        "dispersion": read.dispersion,
        "above_fast_ma": read.above_fast_ma,
        "above_slow_ma": read.above_slow_ma,
        "acceleration": None if read.acceleration is None else round(read.acceleration, 2),
        "score": read.score,
        "members": read.members,
        "components": [{"key": c.key, "value": c.rounded, "note": c.note} for c in read.components],
    }


def _company_payload(read: logic.CompanyRead) -> dict[str, Any]:
    return {
        "symbol": read.symbol,
        "name": read.name,
        "sector": read.sector,
        "industry": read.industry,
        "market_cap": None if read.market_cap is None else round(read.market_cap, 2),
        "last_close": round(read.last_close, 4),
        "returns": {k: (None if v is None else round(v, 2)) for k, v in read.returns.items()},
        "relative_to_sector": {k: (None if v is None else round(v, 2)) for k, v in read.relative_to_sector.items()},
        "distance_to_52w_high_pct": (
            None if read.distance_to_52w_high_pct is None else round(read.distance_to_52w_high_pct, 2)
        ),
        "above_fast_ma": read.above_fast_ma,
        "above_slow_ma": read.above_slow_ma,
        "volume_surge": None if read.volume_surge is None else round(read.volume_surge, 2),
        "adv_usd": None if read.adv_usd is None else round(read.adv_usd, 0),
        "days_to_cover": read.days_to_cover,
        "short_interest_chg_pct": read.short_interest_chg_pct,
        "score": read.score,
        "components": [{"key": c.key, "value": c.rounded, "note": c.note} for c in read.components],
    }


async def build_views(executor: AsyncExecutor, *, now: datetime) -> dict[str, dict[str, Any]]:
    """Build the sector list and every per-sector company table.

    Returns a mapping of view_key -> payload, ready to persist. An empty mapping
    means the bar table has nothing usable yet, which is the normal cold-start
    state and is reported rather than papered over.
    """
    since = (now - timedelta(days=LOOKBACK_DAYS)).date()
    etf_rows = await repository.fetch_bars(executor, symbols=list(TRACKED_ETFS), since=since, adjustment=BOARD_BASIS)
    etf_series = _series_by_symbol(etf_rows)
    benchmark = etf_series.get(BENCHMARK)
    if benchmark is None or len(benchmark["closes"]) < logic.MIN_SESSIONS:
        logger.info("equity_sector_views_skipped", reason="benchmark_history_missing")
        return {}

    benchmark_returns = logic.compute_returns(benchmark["closes"])
    universe = await repository.fetch_universe(executor)
    members_by_sector: dict[str, list[dict[str, Any]]] = defaultdict(list)
    members_by_industry: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in universe:
        if row.get("sector"):
            members_by_sector[str(row["sector"])].append(row)
        if row.get("industry"):
            # Themes have no sector population but most have an industry one,
            # which is what gives them a company drill-down.
            members_by_industry[str(row["industry"])].append(row)

    views: dict[str, dict[str, Any]] = {}
    sector_reads: list[logic.SectorRead] = []

    for sector in SECTORS:
        series = etf_series.get(sector.etf)
        if series is None or len(series["closes"]) < logic.MIN_SESSIONS:
            logger.info("equity_sector_skipped", sector=sector.key, reason="etf_history_missing")
            continue

        if sector.is_theme:
            members = [row for industry in sector.screener_industries for row in members_by_industry.get(industry, [])]
        else:
            members = members_by_sector.get(sector.key, [])

        member_series: dict[str, dict[str, list[float]]] = {}
        if members:
            member_rows = await repository.fetch_bars(
                executor,
                symbols=[str(m["symbol"]) for m in members],
                since=since,
                adjustment=BOARD_BASIS,
            )
            member_series = _series_by_symbol(member_rows)

        # Breadth stays a sector-only number. A theme's industry population is
        # far wider than its ETF's holdings (209 software names against a few
        # dozen in IGV), so breadth computed over it would describe a different
        # basket than the row's own return — a drill-down is honest, a breadth
        # reading would not be.
        breadth, dispersion = (
            logic.breadth_and_dispersion([s["closes"] for s in member_series.values()])
            if member_series and not sector.is_theme
            else (None, None)
        )

        read = _read_sector(
            sector,
            series,
            benchmark_returns=benchmark_returns,
            breadth=breadth,
            dispersion=dispersion,
            members=len(member_series),
        )
        sector_reads.append(read)

        if member_series:
            companies = await _read_companies(
                executor,
                members=members,
                member_series=member_series,
                sector_returns=read.returns,
                sector_key=sector.key,
            )
            views[company_view_key(sector.key)] = {
                "sector": _sector_payload(read),
                "generated_at": now.isoformat(),
                "count": len(companies),
                "companies": companies,
            }

    sector_reads.sort(key=lambda r: -r.score)
    coverage = await repository.coverage(executor, adjustment=BOARD_BASIS)
    views[SECTORS_VIEW_KEY] = {
        "generated_at": now.isoformat(),
        "benchmark": BENCHMARK,
        "benchmark_returns": {k: (None if v is None else round(v, 2)) for k, v in benchmark_returns.items()},
        "coverage": {
            "symbols": int(coverage.get("symbols") or 0),
            "bars": int(coverage.get("bars") or 0),
            "newest_session": (coverage["newest"].isoformat() if coverage.get("newest") is not None else None),
        },
        "count": len(sector_reads),
        "sectors": [_sector_payload(r) for r in sector_reads],
    }
    return views


def _read_sector(
    sector: Any,
    series: dict[str, list[float]],
    *,
    benchmark_returns: dict[str, float | None],
    breadth: float | None,
    dispersion: float | None,
    members: int,
) -> logic.SectorRead:
    closes = series["closes"]
    returns = logic.compute_returns(closes)
    relative = logic._relative(returns, benchmark_returns)
    fast = logic.moving_average(closes, logic.MA_FAST)
    slow = logic.moving_average(closes, logic.MA_SLOW)
    rel_1m, rel_3m = relative.get("1m"), relative.get("3m")
    acceleration = None if (rel_1m is None or rel_3m is None) else rel_1m - rel_3m
    above_fast = None if fast is None else closes[-1] > fast
    score, components = logic.sector_score(relative, acceleration=acceleration, breadth=breadth, above_fast=above_fast)
    return logic.SectorRead(
        key=sector.key,
        etf=sector.etf,
        label=sector.label,
        is_theme=sector.is_theme,
        last_close=closes[-1],
        returns=returns,
        relative=relative,
        breadth=breadth,
        dispersion=dispersion,
        above_fast_ma=above_fast,
        above_slow_ma=None if slow is None else closes[-1] > slow,
        acceleration=acceleration,
        score=score,
        components=components,
        members=members,
    )


async def _read_companies(
    executor: AsyncExecutor,
    *,
    members: list[dict[str, Any]],
    member_series: dict[str, dict[str, list[float]]],
    sector_returns: dict[str, float | None],
    sector_key: str,
) -> list[dict[str, Any]]:
    """Score a sector's members against their own sector, liquid ones only."""
    short_interest = await repository.fetch_short_interest(executor, symbols=[str(m["symbol"]) for m in members])
    reads: list[logic.CompanyRead] = []
    for member in members:
        symbol = str(member["symbol"])
        series = member_series.get(symbol)
        if series is None or len(series["closes"]) < logic.MIN_SESSIONS:
            continue
        closes, volumes = series["closes"], series["volumes"]
        adv = _adv_usd(closes, volumes)
        if adv is None or adv < MIN_ADV_USD:
            continue

        returns = logic.compute_returns(closes)
        relative = logic._relative(returns, sector_returns)
        fast = logic.moving_average(closes, logic.MA_FAST)
        slow = logic.moving_average(closes, logic.MA_SLOW)
        above_fast = None if fast is None else closes[-1] > fast
        distance = logic.distance_to_high_pct(closes)
        surge = logic.volume_surge(volumes)
        si = short_interest.get(symbol) or {}
        days_to_cover = float(si["days_to_cover"]) if si.get("days_to_cover") is not None else None
        score, components = logic.company_score(
            relative,
            distance_to_high=distance,
            volume_surge_ratio=surge,
            above_fast=above_fast,
            days_to_cover=days_to_cover,
        )
        reads.append(
            logic.CompanyRead(
                symbol=symbol,
                name=member.get("name"),
                sector=sector_key,
                industry=member.get("industry"),
                market_cap=float(member["market_cap"]) if member.get("market_cap") is not None else None,
                last_close=closes[-1],
                returns=returns,
                relative_to_sector=relative,
                distance_to_52w_high_pct=distance,
                above_fast_ma=above_fast,
                above_slow_ma=None if slow is None else closes[-1] > slow,
                volume_surge=surge,
                adv_usd=adv,
                days_to_cover=days_to_cover,
                short_interest_chg_pct=(float(si["change_pct"]) if si.get("change_pct") is not None else None),
                score=score,
                components=components,
            )
        )

    reads.sort(key=lambda r: -r.score)
    return [_company_payload(r) for r in reads[:COMPANIES_PER_SECTOR]]
