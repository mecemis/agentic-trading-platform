"""Read surface for the value screen.

Two things this surface is careful about, because both have misled a reader of
an earlier screen on this platform.

**A refused company is served, not hidden.** ``only_passing=false`` returns the
excluded rows with the reasons they failed, because "why isn't X on the list" is
the question a screen gets asked most and re-running the pipeline is not an
answer.

**Nulls stay null.** A block with too few factors has no score, and that is not
zero — zero is the cohort mean, which would be a claim nobody measured. The
serializer never substitutes.

**The ranking ships with its base rates.** Every row carries an implied upside,
which is arithmetic on today's multiples and not a forecast. Served alone it
would be read as one. So the measured record travels beside it: what companies
in each decile actually went on to do, from 0075. A market with no matured
outcomes returns an EMPTY base-rate list rather than borrowing another market's
— BIST's record started yesterday, and showing US numbers against a Turkish
company would be the most convincing wrong thing on the page.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from market_data_svc.fundamental_metrics import repository as fundamentals_repository
from market_data_svc.value_screen import explain, repository, scorer
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/value-screen", tags=["value-screen"])

MARKETS = ("bist", "us")
VERDICTS = ("undervalued", "neutral", "excluded")

#: The horizon the base rates are quoted over. Twelve months: the screen is a
#: medium-and-long-term tool, and it is the horizon where the measured decile
#: separation was widest.
BASE_RATE_HORIZON = 252


def as_numbers(value: Any) -> Any:
    """NUMERIC arrives as a JSON string through pydantic v2. ``None`` stays
    ``None`` — see the module docstring."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: as_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [as_numbers(v) for v in value]
    return value


def _payload(body: dict[str, Any]) -> dict[str, Any]:
    converted = as_numbers(body)
    assert isinstance(converted, dict)  # noqa: S101 — a mapping in, a mapping out
    return converted


@router.get("/coverage", summary="What the latest run scored, per market")
async def coverage() -> dict[str, Any]:
    try:
        async with get_session() as session:
            markets = await repository.summary(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return _payload({"markets": markets})


@router.get("/outcomes", summary="What has been logged, and how much of it has matured")
async def outcomes_summary() -> dict[str, Any]:
    """Declared before ``/{market}``: "outcomes" is a plausible market name."""
    try:
        async with get_session() as session:
            rows = await repository.outcome_summary(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return _payload({"horizons": rows})


@router.get("/{market}/scorecard", summary="Does the ranking actually order companies?")
async def scorecard(market: str) -> dict[str, Any]:
    """The validation contract, from matured outcomes only.

    ``independent_periods`` is served beside ``scored`` and is the number that
    bounds the confidence: monthly rankings over a twelve-month horizon overlap
    almost entirely, so tens of thousands of rows can be two or three pieces of
    evidence. A consumer that reads only the row count will believe the weakest
    result here is the best-supported one.
    """
    key = market.strip().lower()
    if key not in MARKETS:
        raise HTTPException(status_code=400, detail=f"{market} is not a covered market ({', '.join(MARKETS)})")
    try:
        async with get_session() as session:
            reports = await scorer.report(session, market=key)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return _payload(
        {
            "market": key,
            "horizons": [
                {
                    "horizon_sessions": report.horizon_sessions,
                    "scored": report.scored,
                    "independent_periods": report.independent_periods,
                    "spearman_ic": report.spearman_ic,
                    "decile_spread": report.decile_spread,
                    "spread_after_costs": report.spread_after_costs,
                    "top_decile_excess": report.top_decile_excess,
                    "block_ic": report.block_ic,
                    "deciles": [
                        {
                            "decile": d.decile,
                            "count": d.count,
                            "mean_excess": d.mean_excess,
                            "median_excess": d.median_excess,
                            "hit_rate": d.hit_rate,
                        }
                        for d in report.deciles
                    ],
                }
                for report in reports
            ],
        }
    )


@router.get("/{market}", summary="The ranking for one market")
async def screen(
    market: str,
    as_of: date | None = Query(default=None, description="Defaults to the most recent run."),
    verdict: str | None = Query(default=None, description="undervalued, neutral or excluded"),
    sector: str | None = Query(default=None),
    include_excluded: bool = Query(default=False, description="Also return companies that failed a gate"),
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    key = market.strip().lower()
    if key not in MARKETS:
        raise HTTPException(status_code=400, detail=f"{market} is not a covered market ({', '.join(MARKETS)})")
    if verdict is not None and verdict not in VERDICTS:
        raise HTTPException(status_code=400, detail=f"{verdict} is not a verdict ({', '.join(VERDICTS)})")
    try:
        async with get_session() as session:
            run_date = as_of or await repository.latest_as_of(session, market=key)
            if run_date is None:
                # An empty store has a true answer, and it is not an error: the
                # screen has not run yet.
                return _payload({"market": key, "as_of": None, "count": 0, "companies": []})
            rows = await repository.screen(
                session,
                market=key,
                as_of=run_date,
                only_passing=not include_excluded,
                sector=sector,
                verdict=verdict,
                limit=limit,
            )
            base_rates = await repository.decile_base_rates(session, market=key, horizon=BASE_RATE_HORIZON)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return _payload(
        {
            "market": key,
            "as_of": run_date,
            "count": len(rows),
            "companies": rows,
            "base_rate_horizon_sessions": BASE_RATE_HORIZON,
            "base_rates": base_rates,
        }
    )


#: Cohort members shown beside the company. Enough to establish what ordinary
#: looks like without turning the page into a second ranking.
PEER_SAMPLE = 8


@router.get("/{market}/{symbol}/detail", summary="Everything one company's case rests on")
async def detail(market: str, symbol: str) -> dict[str, Any]:
    """One company, assembled for a reader rather than for a table.

    Returns the scored row, the findings that explain it in sentences, the
    fundamentals history that shows the trend, the cohort it was measured
    against, and the measured base rate for its decile.

    The findings are built server-side on purpose. A page that shipped the raw
    figures and left the interpretation to the reader is exactly what the
    operator said they could not use.
    """
    key = market.strip().lower()
    if key not in MARKETS:
        raise HTTPException(status_code=400, detail=f"{market} is not a covered market ({', '.join(MARKETS)})")
    code = symbol.strip().upper()

    try:
        async with get_session() as session:
            row = await repository.one_company(session, market=key, symbol=code)
            if row is None:
                raise HTTPException(status_code=404, detail=f"{code} has not been scored in {key}")

            history = await fundamentals_repository.for_symbol(session, market=key, symbol=code)
            cohort = await repository.cohort_rows(session, market=key, as_of=row["as_of"], cohort=row["cohort"])
            base_rates = await repository.decile_base_rates(session, market=key, horizon=BASE_RATE_HORIZON)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc

    latest = history[0] if history else {}
    findings = explain.build({**row, **_flow_figures(latest)}, history)

    # Peers nearest in score, not the cohort's best: the question the page
    # answers is "what does ordinary look like here", not "who won".
    anchor = row.get("composite")
    peers = [p for p in cohort if p["symbol"] != code and p.get("composite") is not None]
    if anchor is not None:
        peers.sort(key=lambda p: abs(float(p["composite"]) - float(anchor)))
    my_decile = row.get("decile")
    base_rate = next((b for b in base_rates if b["decile"] == my_decile), None)

    return _payload(
        {
            "market": key,
            "symbol": code,
            "company": row,
            "findings": findings,
            "history": history[:12],
            "peers": peers[:PEER_SAMPLE],
            "cohort_size": len(cohort),
            "base_rate": base_rate,
            "base_rate_horizon_sessions": BASE_RATE_HORIZON,
        }
    )


def _flow_figures(period: dict[str, Any]) -> dict[str, Any]:
    """The two derived figures the findings need that the score row lacks.

    Cash conversion compares reported profit with the cash it produced, and both
    live on the fundamentals row rather than the score row.
    """
    return {
        "net_income": period.get("net_income"),
        "operating_cash_flow": period.get("operating_cash_flow"),
    }


@router.get("/{market}/{symbol}", summary="One company's score history")
async def company(
    market: str,
    symbol: str,
    limit: int = Query(default=60, ge=1, le=500),
) -> dict[str, Any]:
    key = market.strip().lower()
    if key not in MARKETS:
        raise HTTPException(status_code=400, detail=f"{market} is not a covered market ({', '.join(MARKETS)})")
    code = symbol.strip().upper()
    try:
        async with get_session() as session:
            rows = await repository.symbol_history(session, market=key, symbol=code, limit=limit)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if not rows:
        raise HTTPException(status_code=404, detail=f"{code} has not been scored in {key}")
    return _payload({"market": key, "symbol": code, "count": len(rows), "runs": rows})
