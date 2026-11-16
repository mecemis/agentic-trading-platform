"""Measuring what each BIST share moves with, and splitting a given move up.

Two passes with different lifetimes. ``rebuild`` is the expensive one: it fetches
the currency, assembles three factor return series, and fits every ticker over
both windows — a few seconds for the whole market, run daily. ``explain`` is the
cheap read the dashboard makes, which reuses the stored betas.

The factor series are built ONCE and shared across every company. Besides being
faster, it is the only way to guarantee that two shares' betas are comparable:
per-symbol factor construction would let a ticker with a short history silently
get a differently-aligned oil series than its neighbour.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.macro_attribution import regression, repository, sources
from platform_observability import get_logger

logger = get_logger(__name__)

#: The market factor, read from what the regime layer already stores.
BIST_INDEX = "XU100"

#: The energy proxy. XLE is the only oil-linked series with real depth in this
#: database — USO, BNO, XOP, DBC and UNG all have ZERO bars, so there is no
#: purer crude series to prefer. It carries US equity beta along with the oil
#: price; the market factor absorbs some of that, and what remains is the reason
#: the oil beta is reported next to an R² rather than on its own.
OIL_PROXY = "XLE"

#: How far back a first ingest reaches. Enough to fit the long window with room
#: for the holidays and non-overlapping calendars the inner join discards.
CURRENCY_BACKFILL_DAYS = 1500

#: Re-asked every pass. The ECB restates almost nothing, but a run that failed
#: mid-week would otherwise leave a hole nothing goes back for.
CURRENCY_OVERLAP_DAYS = 10

#: Calendar days of history loaded to fit the long window. 250 sessions is about
#: 14 months of calendar; the margin covers holidays and the alignment losses.
HISTORY_DAYS = 620

#: Sessions the dashboard explains by default — roughly a working week, which is
#: the span an operator means by "it has been rising for a few days".
RECENT_SESSIONS = 5


async def ingest_currency(session: AsyncExecutor, *, now: datetime) -> int:
    """Bring USD/TRY up to date, extending the stored series rather than replacing it."""
    today = now.date()
    last = await repository.series_last_date(session, series=sources.USDTRY)
    first = (last - timedelta(days=CURRENCY_OVERLAP_DAYS)) if last else today - timedelta(days=CURRENCY_BACKFILL_DAYS)
    points = await sources.fetch_usdtry(first, today)
    written = await repository.upsert_series(
        session, series=sources.USDTRY, source=sources.SOURCE_NAME, points=points, now=now
    )
    logger.info("macro_series.ingested", series=sources.USDTRY, first=str(first), rows=written)
    return written


async def load_factors(session: AsyncExecutor, *, since: date) -> tuple[list[date], dict[str, dict[date, float]]]:
    """The three factor return series, on the BIST session calendar.

    Returns the session list alongside, because the oil lag has to be taken
    along the calendar the SHARE trades on and only the index knows that
    calendar — a weekend or a Turkish holiday is not one row back in XLE.
    """
    index = await repository.index_series(session, market="bist", symbol=BIST_INDEX, since=since)
    oil = await repository.etf_series(session, symbol=OIL_PROXY, since=since)
    currency = await repository.macro_series(session, series=sources.USDTRY, since=since)

    market_returns = regression.returns(index)
    session_dates = sorted(market_returns)

    factors = {
        "market": market_returns,
        "oil": regression.lag(regression.returns(oil), session_dates),
        "fx": regression.returns(currency),
    }

    # An empty factor is a broken ingest, and it does not announce itself: the
    # inner join in `align` simply returns nothing, every company reports
    # "insufficient_history", and 600 identical per-company failures look like a
    # market of illiquid shares rather than one missing series. Name it here.
    empty = sorted(name for name, values in factors.items() if not values)
    if empty:
        raise ValueError(
            f"factor series empty: {', '.join(empty)} — no beta can be fitted. "
            f"Run the currency ingest and check XU100/{OIL_PROXY} coverage since {since}."
        )

    return session_dates, factors


async def rebuild(session: AsyncExecutor, *, as_of: date, now: datetime) -> dict[str, Any]:
    """Fit every BIST ticker over both windows and store the result.

    Skips are counted by reason rather than dropped. A run that fits 300 of 800
    names is either a healthy market with a long tail of illiquid tickers or a
    broken oil series, and the two are indistinguishable from a success count.
    """
    since = as_of - timedelta(days=HISTORY_DAYS)
    session_dates, factors = await load_factors(session, since=since)
    if not session_dates:
        logger.warning("macro_attribution.no_factor_history", as_of=str(as_of))
        return {"as_of": as_of, "fitted": 0, "skipped": {"no_factor_history": 1}}

    closes = await repository.bist_closes(session, since=since)
    rows: list[dict[str, Any]] = []
    skipped: dict[str, int] = {}
    fitted = 0

    for symbol, history in closes.items():
        share_returns = regression.returns([point for point in history if point[0] <= as_of])
        for window in (regression.SHORT_WINDOW, regression.LONG_WINDOW):
            betas = _fit_window(share_returns, factors, window=window)
            if betas.skipped is not None:
                skipped[betas.skipped] = skipped.get(betas.skipped, 0) + 1
            else:
                fitted += 1
            rows.append(
                {
                    "symbol": symbol,
                    "as_of": as_of,
                    "window_sessions": window,
                    "observations": betas.observations,
                    "market_beta": betas.market,
                    "oil_beta": betas.oil,
                    "fx_beta": betas.fx,
                    "market_se": betas.market_se,
                    "oil_se": betas.oil_se,
                    "fx_se": betas.fx_se,
                    "r_squared": betas.r_squared,
                    "residual_vol": betas.residual_vol,
                    "now": now,
                }
            )

    await repository.upsert_betas(session, rows)
    logger.info("macro_attribution.rebuilt", as_of=str(as_of), symbols=len(closes), fitted=fitted, skipped=skipped)
    return {"as_of": as_of, "symbols": len(closes), "fitted": fitted, "skipped": skipped}


def _fit_window(
    share_returns: dict[date, float],
    factors: dict[str, dict[date, float]],
    *,
    window: int,
) -> regression.Betas:
    """Fit one window, taking the most recent ``window`` sessions that align.

    The window is trimmed AFTER alignment, not before. Trimming first would hand
    the fit a 60-day slice that loses a third of its rows to holidays and then
    report it as a 60-day beta.
    """
    if not share_returns:
        return regression.Betas(0, None, None, None, None, None, skipped="insufficient_history")
    dates, x, y = regression.align(share_returns, factors)
    if len(dates) > window:
        x, y = x[-window:], y[-window:]
    return regression.fit(x, y)


async def explain(
    session: AsyncExecutor,
    *,
    symbol: str,
    as_of: date,
    sessions: int = RECENT_SESSIONS,
) -> dict[str, Any]:
    """Split a share's recent sessions into factor moves and what is left over.

    Uses the SHORT window's betas. A move that happened this week should be
    explained by how the company has been behaving lately, not by an average
    that reaches back through a different regime.
    """
    stored = await repository.betas_for_symbol(session, symbol=symbol, as_of=as_of)
    row = next((r for r in stored if r["window_sessions"] == regression.SHORT_WINDOW), None)
    long_row = next((r for r in stored if r["window_sessions"] == regression.LONG_WINDOW), None)

    if row is None or row["market_beta"] is None:
        return {
            "symbol": symbol,
            "as_of": as_of,
            "available": False,
            # Names the reason rather than returning an empty body: "we have not
            # measured this company" and "this company did not move" have to
            # look different on screen.
            "reason": "not_fitted",
            "sessions": [],
        }

    betas = _betas_from_row(row)

    since = as_of - timedelta(days=HISTORY_DAYS)
    _, factors = await load_factors(session, since=since)
    closes = await repository.bist_closes(session, since=as_of - timedelta(days=60))
    share_returns = regression.returns([point for point in closes.get(symbol, []) if point[0] <= as_of])

    # Selected on the SHARE's own sessions, not on the intersection with every
    # factor. A US holiday costs the oil observation for one Istanbul session,
    # and skipping that session outright would quietly drop a real price move
    # out of the middle of "the last five days".
    recent = sorted(d for d in share_returns if factors["market"].get(d) is not None)[-sessions:]
    attributions = []
    for day in recent:
        # Optional-valued on purpose: a factor with no observation this session
        # is passed through as None so `attribute` can name the gap, rather than
        # being dropped from the mapping where it would read as zero.
        observed: dict[str, float | None] = {name: factors[name].get(day) for name in regression.FACTORS}
        split = regression.attribute(betas, day, share_returns[day], observed)
        if split is not None:
            attributions.append(split)

    return {
        "symbol": symbol,
        "as_of": as_of,
        "available": True,
        "betas": _beta_payload(betas, window=regression.SHORT_WINDOW),
        "long_betas": _long_beta_payload(long_row),
        "sessions": [_session_payload(a) for a in attributions],
        "totals": _totals(attributions),
    }


def _betas_from_row(row: dict[str, Any]) -> regression.Betas:
    def _opt(field: str) -> float | None:
        value = row.get(field)
        return float(value) if value is not None else None

    return regression.Betas(
        observations=int(row["observations"]),
        market=_opt("market_beta"),
        oil=_opt("oil_beta"),
        fx=_opt("fx_beta"),
        r_squared=_opt("r_squared"),
        residual_vol=_opt("residual_vol"),
        market_se=_opt("market_se"),
        oil_se=_opt("oil_se"),
        fx_se=_opt("fx_se"),
    )


def _beta_payload(betas: regression.Betas, *, window: int) -> dict[str, Any]:
    """One window's loadings, each shipped WITH whether it is distinguishable
    from zero. The flag travels beside the number so the dashboard cannot render
    a noisy beta as a finding by forgetting to check."""
    return {
        "window_sessions": window,
        "observations": betas.observations,
        "r_squared": betas.r_squared,
        "residual_vol": betas.residual_vol,
        "factors": {
            name: {
                "beta": betas.beta_for(name),
                "std_error": betas.std_error_for(name),
                "t_statistic": betas.t_statistic(name),
                "measured": betas.is_measured(name),
            }
            for name in regression.FACTORS
        },
    }


def _long_beta_payload(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None or row["market_beta"] is None:
        return None
    return _beta_payload(_betas_from_row(row), window=int(row["window_sessions"]))


def _session_payload(split: regression.Attribution) -> dict[str, Any]:
    return {
        "trade_date": split.trade_date,
        "actual": split.actual,
        "market": split.contributions["market"],
        "oil": split.contributions["oil"],
        "fx": split.contributions["fx"],
        "expected": split.expected,
        "residual": split.residual,
        "residual_z": split.residual_z,
        "company_specific": split.is_company_specific,
        "missing": list(split.missing),
    }


def _totals(attributions: list[regression.Attribution]) -> dict[str, Any] | None:
    """The period's move and its split.

    Returns COMPOUND, contributions SUMMED. Compounding is what the price
    actually did; the factor legs are daily contributions that have no compound
    meaning of their own, so they are added and the small difference between the
    two conventions lands in the residual — where an unexplained remainder
    already belongs.
    """
    if not attributions:
        return None

    compound = 1.0
    for split in attributions:
        compound *= 1.0 + split.actual

    contributions = {name: sum(split.contributions[name] for split in attributions) for name in regression.FACTORS}
    actual = compound - 1.0
    expected = sum(contributions.values())
    unusual = [split for split in attributions if split.is_company_specific]
    return {
        "sessions": len(attributions),
        "actual": actual,
        **contributions,
        "expected": expected,
        "residual": actual - expected,
        "company_specific_sessions": len(unusual),
        #: Share of the move the three factors account for. Clamped into [0, 1]
        #: and left None when the move is tiny: a 0.02% move split into a 0.5%
        #: factor leg and a -0.48% residual is arithmetically "2400% macro", a
        #: ratio that is true and useless.
        "explained_fraction": _explained_fraction(actual, expected),
    }


#: Below this absolute move the explained/unexplained split is not reported —
#: dividing by a number near zero produces a percentage that swamps the page.
_MIN_MEANINGFUL_MOVE = 0.005


def _explained_fraction(actual: float, expected: float) -> float | None:
    if abs(actual) < _MIN_MEANINGFUL_MOVE:
        return None
    return max(0.0, min(1.0, 1.0 - abs(actual - expected) / abs(actual)))
