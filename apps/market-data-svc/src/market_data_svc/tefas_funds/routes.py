"""HTTP shell for the fund lane. F0 serves what was ingested, nothing derived.

The ranking, the real returns and the flow measure all arrive with F1. What is
here is the surface that makes the ingest verifiable: what the universe holds,
how deep the history goes, and what the yardsticks read.

Coverage answers 200 with zeroes rather than 503 — an empty store is a true
answer to "how much is there", and it is the answer an operator checking on a
running backfill needs. The universe endpoint does refuse: an empty fund list
and "the first cycle has not finished" look identical to a client, and only one
of them is something to act on.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query
from pydantic import BaseModel, Field

from market_data_svc.tefas_funds import day as day_view
from market_data_svc.tefas_funds import detail as detail_builder
from market_data_svc.tefas_funds import forecast_service, forecasting, model_portfolios, repository
from market_data_svc.tefas_funds import holdings as holdings_logic
from market_data_svc.tefas_funds import macro as macro_logic
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/funds", tags=["funds"])


def payload_as_numbers(payload: dict[str, Any]) -> dict[str, Any]:
    """:func:`as_numbers` over a response body, keeping the route's return type."""
    converted = as_numbers(payload)
    assert isinstance(converted, dict)  # noqa: S101 — a mapping in, a mapping out
    return converted


def as_numbers(value: Any) -> Any:
    """Send NUMERIC columns as JSON numbers, not strings.

    Postgres NUMERIC arrives as ``Decimal`` and this stack serialises those as
    quoted strings, while INTEGER columns go out as numbers. The two look
    identical in a payload dump and behave completely differently in the page: a
    string fails every ``Number.isFinite`` guard, so a fund's whole row of
    returns renders as "–" while its investor count renders fine. The first
    build of the radar shipped exactly that — every measured column blank, no
    error anywhere.

    Applied at the HTTP boundary only. In-process readers (the analytics pass,
    and later the AI layer) keep the Decimals, which is what they should have.
    """
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Mapping):
        return {key: as_numbers(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [as_numbers(item) for item in value]
    return value


@router.get("/coverage", summary="How much TEFAS history is stored")
async def coverage() -> dict[str, Any]:
    try:
        async with get_session() as session:
            stored = await repository.coverage(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return {
        "funds": int(stored.get("funds") or 0),
        "daily_rows": int(stored.get("rows") or 0),
        "sessions": int(stored.get("sessions") or 0),
        "oldest": stored.get("oldest"),
        "newest": stored.get("newest"),
        "returns_as_of": stored.get("returns_as_of"),
        "benchmarks_as_of": stored.get("benchmarks_as_of"),
    }


@router.get("", summary="The fund universe with its latest stored session")
async def list_funds(
    kategori: str | None = Query(default=None, description="Umbrella category to filter on"),
    tefas_only: bool = Query(
        default=True,
        description=(
            "Keep only funds confirmed tradeable on TEFAS. The daily feed carries every "
            "investment fund, including ones no retail investor can buy."
        ),
    ),
    limit: int = Query(default=3000, ge=1, le=5000),
) -> dict[str, Any]:
    try:
        async with get_session() as session:
            rows = await repository.fetch_universe(session, kategori=kategori, tefas_only=tefas_only, limit=limit)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if not rows:
        raise HTTPException(
            status_code=503,
            detail=(
                "No funds stored yet. The TEFAS ingest reads the current month, the period "
                "returns and the benchmarks on each cycle; this resolves once it has run."
            ),
        )
    logger.info("funds_universe_served", count=len(rows), kategori=kategori)
    return payload_as_numbers({"count": len(rows), "funds": rows})


@router.get("/benchmarks", summary="What the yardsticks returned over the stored period")
async def benchmarks() -> dict[str, Any]:
    """BIST100, BIST30, gold, USD, EUR, deposit rate and CPI, as percentages.

    CPI and the deposit rate are the two that matter most here: a Turkish fund's
    nominal return says very little until it is read against them.
    """
    try:
        async with get_session() as session:
            rows = await repository.fetch_latest_benchmarks(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return payload_as_numbers({"count": len(rows), "benchmarks": rows})


@router.get("/radar", summary="Every tradeable fund with what its own series measures")
async def radar(
    kategori: str | None = Query(default=None, description="Umbrella category to filter on"),
    limit: int = Query(default=3000, ge=1, le=5000),
) -> dict[str, Any]:
    """The screening surface: returns, what they are worth after inflation, how
    the fund is trending, what it costs in risk, and where the money is going.

    Excess returns are computed in the query rather than stored, so the fund's
    return and the yardstick it is measured against live in exactly one place
    each. Nulls travel through untouched — a fund with no one-year figure did
    not return zero, it did not exist — and sorting is left to the caller for
    the same reason: there is no single right ranking here, and picking one in
    the API would hide that.
    """
    try:
        async with get_session() as session:
            rows = await repository.fetch_radar(session, kategori=kategori, limit=limit)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if not rows:
        raise HTTPException(
            status_code=503,
            detail=(
                "No fund radar yet. The TEFAS cycle ingests the universe and then measures it; "
                "this resolves once it has run."
            ),
        )
    measured = sum(1 for r in rows if r.get("trend") is not None)
    logger.info("funds_radar_served", count=len(rows), measured=measured, kategori=kategori)
    return payload_as_numbers(
        {
            "count": len(rows),
            # How many rows carry derived measures at all. A fund listed but not
            # measured has too short a history, and the page has to say so
            # rather than render empty cells that read as zeroes.
            "measured": measured,
            "funds": rows,
        }
    )


@router.get("/day", summary="What the universe did on its last session")
async def day() -> dict[str, Any]:
    """The trading day: breadth, category medians and the extremes.

    Deliberately not a ranking. A single session is the noisiest possible
    version of past return, and past return was measured on this data and does
    not persist — so the movers are reported as what happened, never as what to
    buy. The deposit rate for the same calendar span travels with them, because
    over a weekend cash earns three days and a fund earns none.
    """
    try:
        async with get_session() as session:
            rows = await repository.fetch_day_moves(session)
            deposit = await repository.fetch_benchmark_return(session, kod="MEVDUAT FAIZI", periyod=12)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if not rows:
        raise HTTPException(
            status_code=503,
            detail="no session stored yet — the TEFAS ingest cycle has not completed",
        )
    return payload_as_numbers(day_view.summarise(rows, deposit_rate_pct=deposit))


@router.get("/splits", summary="Unit splits, which make that day's flow unreadable")
async def splits() -> dict[str, Any]:
    """Days a fund restated its units rather than sold them.

    Published because they are the reason a flow figure is missing. On the day
    TKM split 10,000-for-1 the naive reading would have been an inflow worth
    91% of the fund.
    """
    try:
        async with get_session() as session:
            rows = await repository.fetch_splits(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return payload_as_numbers({"count": len(rows), "splits": rows})


@router.get("/disclosures", summary="SPK bulletin decisions and newswire items about funds")
async def disclosures(
    kaynak: str | None = Query(default=None, description="'spk' or 'news'; omit for both"),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    """The announcement feed.

    KAP is absent by measurement, not oversight: its company feed carried 69
    portfolio-company disclosures across August 2026 and all of them were
    share-trade notices about listed stocks, while its fund section covers only
    exchange-traded funds. Open-end funds report to SPK, so SPK is the source.
    """
    try:
        async with get_session() as session:
            rows = await repository.fetch_recent_disclosures(session, kaynak=kaynak, limit=limit)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return payload_as_numbers({"count": len(rows), "disclosures": rows})


class HoldingCreate(BaseModel):
    """A position the operator is recording, not one the platform manages.

    Nothing downstream reads this: no sizing, no risk check, no order. TEFAS
    orders go through a bank or broker and no retail API exists for them, so a
    holding here can only ever be a note.
    """

    fon_kodu: str = Field(min_length=1, max_length=16)
    #: Units. Fractional, because TEFAS sells fractional units.
    adet: float = Field(gt=0)
    #: Price per unit at purchase — the number on the statement, not the total.
    birim_maliyet: float = Field(gt=0)
    alim_tarihi: date
    not_metni: str | None = Field(default=None, max_length=500)


@router.get("/holdings", summary="Hand-entered positions, valued against cost and against cash")
async def list_holdings() -> dict[str, Any]:
    """The operator's own book.

    Every figure is stated against what the same money would have done in a
    deposit account over the same days, because a nominal gain in this market
    routinely hides a real loss.
    """
    try:
        async with get_session() as session:
            rows = await repository.fetch_holdings(session)
            deposit = await repository.fetch_risk_free_rate(session, periyod=12)
            splits = await repository.fetch_splits_for(session, fund_codes=sorted({str(r["fon_kodu"]) for r in rows}))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc

    valuations = [
        holdings_logic.value_holding(
            holding_id=int(row["id"]),
            fon_kodu=str(row["fon_kodu"]),
            adet=float(row["adet"]),
            birim_maliyet=float(row["birim_maliyet"]),
            alim_tarihi=row["alim_tarihi"],
            son_fiyat=float(row["son_fiyat"]) if row["son_fiyat"] is not None else None,
            son_seans=row["son_seans"],
            deposit_rate_pct=deposit,
            split_dates=frozenset(splits.get(str(row["fon_kodu"]), set())),
        )
        for row in rows
    ]
    weights = holdings_logic.weights(valuations)
    summary = holdings_logic.summarise(valuations)
    identity = {int(r["id"]): r for r in rows}

    return payload_as_numbers(
        {
            "count": len(valuations),
            "summary": vars(summary),
            "deposit_rate_pct": deposit,
            "holdings": [
                {
                    **vars(v),
                    "fon_unvan": identity[v.holding_id].get("fon_unvan"),
                    "kategori": identity[v.holding_id].get("kategori"),
                    "not_metni": identity[v.holding_id].get("not_metni"),
                    "agirlik_pct": weights.get(v.holding_id),
                }
                for v in valuations
            ],
        }
    )


@router.post("/holdings", status_code=201, summary="Record a position")
async def create_holding(body: HoldingCreate = Body(...)) -> dict[str, Any]:
    code = body.fon_kodu.strip().upper()
    now = get_clock().now()
    try:
        async with get_session() as session:
            # Refused rather than stored: a typo'd code would sit in the book
            # forever with no price, quietly excluded from every total.
            if not await repository.fund_exists(session, fon_kodu=code):
                raise HTTPException(status_code=422, detail=f"unknown fund {code!r}")
            holding_id = await repository.insert_holding(
                session,
                fon_kodu=code,
                adet=body.adet,
                birim_maliyet=body.birim_maliyet,
                alim_tarihi=body.alim_tarihi,
                not_metni=body.not_metni,
                now=now,
            )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    logger.info("fund_holding_recorded", holding_id=holding_id, fon_kodu=code)
    return {"id": holding_id, "fon_kodu": code}


@router.delete("/holdings/{holding_id}", summary="Remove a recorded position")
async def remove_holding(holding_id: int) -> dict[str, Any]:
    try:
        async with get_session() as session:
            removed = await repository.delete_holding(session, holding_id=holding_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if not removed:
        raise HTTPException(status_code=404, detail=f"no holding {holding_id}")
    logger.info("fund_holding_removed", holding_id=holding_id)
    return {"id": holding_id, "removed": True}


@router.get("/macro", summary="The macro path, derived from the stored yardsticks")
async def macro() -> dict[str, Any]:
    """Where inflation, the deposit rate and the markets are heading.

    Derived rather than fetched: the six trailing windows already stored for
    every benchmark are a trajectory once annualised, and they are the same
    series the fund returns are measured against — so this block and the return
    table cannot disagree. TCMB's EVDS service was checked and refuses without a
    registered key.
    """
    try:
        async with get_session() as session:
            rows = await repository.fetch_all_benchmarks(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if not rows:
        raise HTTPException(status_code=503, detail="no benchmarks stored yet")
    series = macro_logic.build(rows)
    return payload_as_numbers(
        {
            "series": {code: vars(s) for code, s in series.items()},
            "cash_hurdle": vars(macro_logic.cash_hurdle(series)),
            "windows": list(macro_logic.WINDOWS),
        }
    )


@router.get("/models", summary="Ready-made mixes, built for a goal rather than ranked on past return")
async def list_models() -> dict[str, Any]:
    """The goals on offer, without building any of them."""
    return {
        "goals": [
            {"key": goal.key, "weights": goal.weights, "per_category": goal.per_category}
            for goal in model_portfolios.GOALS
        ],
        # Published so the page can explain the omission rather than leave a
        # reader wondering where the largest category went.
        "excluded_note": "manager-discretion categories carry no defined role and receive no weight",
        "roles": model_portfolios.CATEGORY_ROLES,
    }


class CustomMix(BaseModel):
    """Category weights from elsewhere — the AI allocator, or the operator.

    Only the weights cross this boundary. Fund selection stays here and stays
    deterministic: within a category the differentiator is manager skill, which
    was measured over five years and does not persist, so nothing upstream is
    allowed to name a fund.
    """

    weights: dict[str, float] = Field(min_length=1)
    per_category: int = Field(default=3, ge=1, le=6)
    label: str = Field(default="custom", max_length=48)


@router.post("/models/custom", summary="Build a mix from supplied category weights")
async def build_custom(body: CustomMix = Body(...)) -> dict[str, Any]:
    unknown = sorted(set(body.weights) - set(model_portfolios.CATEGORY_ROLES))
    if unknown:
        # Refused rather than dropped. A category with no defined role cannot be
        # weighted, and silently ignoring it would build a mix that does not add
        # up to what was asked for.
        raise HTTPException(
            status_code=422,
            detail=f"categories with no defined role cannot be weighted: {unknown}",
        )
    total = sum(body.weights.values())
    if not 99.0 <= total <= 101.0:
        raise HTTPException(status_code=422, detail=f"weights sum to {total:.1f}, not 100")

    try:
        async with get_session() as session:
            rows = await repository.fetch_radar(session, limit=5000)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if not rows:
        raise HTTPException(status_code=503, detail="no measured universe yet")

    goal = model_portfolios.Goal(key=body.label, per_category=body.per_category, weights=dict(body.weights))
    picks, achieved = model_portfolios.build(goal, rows)
    if not picks:
        raise HTTPException(
            status_code=422,
            detail="no fund in these categories clears the size and history floors",
        )
    return payload_as_numbers(
        {
            "goal": body.label,
            "hedeflenen_agirlik": body.weights,
            "gerceklesen_agirlik": achieved,
            "picks": [vars(p) for p in picks],
            "profil": vars(model_portfolios.profile(picks, model_portfolios.category_medians(rows))),
        }
    )


@router.get("/models/{goal_key}", summary="One goal's mix, selected from the measured universe")
async def build_model(goal_key: str) -> dict[str, Any]:
    """Build a mix for one goal.

    Past return does not select the funds. Persistence was measured over five
    years and there is none, so selection uses consistency only in the two
    categories where standing WAS measured to persist, and size and liquidity
    everywhere else.
    """
    goal = model_portfolios.GOAL_BY_KEY.get(goal_key)
    if goal is None:
        raise HTTPException(status_code=404, detail=f"unknown goal {goal_key!r}")
    try:
        async with get_session() as session:
            rows = await repository.fetch_radar(session, limit=5000)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if not rows:
        raise HTTPException(
            status_code=503,
            detail="no measured universe yet — the TEFAS cycle has not completed",
        )

    picks, achieved = model_portfolios.build(goal, rows)
    if not picks:
        raise HTTPException(
            status_code=422,
            detail=(
                f"no fund in {goal_key!r}'s categories clears the size and history floors — "
                "the mix would be empty rather than short"
            ),
        )
    return payload_as_numbers(
        {
            "goal": goal.key,
            "hedeflenen_agirlik": goal.weights,
            # Where a category could not be filled its weight is NOT
            # redistributed: a short mix says so rather than quietly becoming a
            # different portfolio under the same name.
            "gerceklesen_agirlik": achieved,
            "picks": [vars(p) for p in picks],
            # The mix's own figures AND the category medians at the same
            # weights, so the selection effect is visible rather than presented
            # as the allocation's merit.
            "profil": vars(model_portfolios.profile(picks, model_portfolios.category_medians(rows))),
        }
    )


class ForecastLog(BaseModel):
    """One AI forecast, handed over to be logged and scored later.

    The payload is the analysis exactly as the model returned it; this service
    freezes each fund's current price against it and settles the calls when
    their horizons elapse.
    """

    model_config = {"extra": "forbid"}

    analysis: dict[str, Any]
    backend: str | None = Field(default=None, max_length=24)
    model: str | None = Field(default=None, max_length=64)
    prompt_version: str | None = Field(default=None, max_length=64)


@router.post("/forecasts", status_code=201, summary="Log an AI forward call so it can be scored later")
async def log_forecast(body: ForecastLog = Body(...)) -> dict[str, Any]:
    """Store the calls. One row per fund per horizon.

    Logging is what separates this from a fortune teller: the record is written
    before the outcome is known, and the scoreboard below is computed from it
    rather than from anyone's memory of what was said.
    """
    try:
        written = await forecast_service.record(
            body.analysis,
            now=get_clock().now(),
            backend=body.backend,
            model=body.model,
            prompt_version=body.prompt_version,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return {"logged": written}


class OutlookLog(BaseModel):
    """One fund's read, handed over so its horizon views can be scored too.

    The read itself is displayed whether or not this succeeds; logging is a
    side-effect of having made a forward statement, not a precondition for
    showing one.
    """

    model_config = {"extra": "forbid"}

    fon_kodu: str = Field(min_length=1, max_length=16)
    analysis: dict[str, Any]
    backend: str | None = Field(default=None, max_length=24)
    model: str | None = Field(default=None, max_length=64)
    prompt_version: str | None = Field(default=None, max_length=64)


@router.post("/forecasts/outlook", status_code=201, summary="Log one fund read's horizon views")
async def log_outlook(body: OutlookLog = Body(...)) -> dict[str, Any]:
    """Store the horizons the read actually called.

    A horizon the read declined ("insufficient") or answered against peers
    rather than cash ("mixed") produces no row: the log holds the claims the
    model made, and a refusal is not one.
    """
    try:
        return await forecast_service.record_outlook(
            body.analysis,
            fon_kodu=body.fon_kodu.strip().upper(),
            now=get_clock().now(),
            backend=body.backend,
            model=body.model,
            prompt_version=body.prompt_version,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc


@router.get("/forecasts", summary="Past forward calls and how they actually turned out")
async def list_forecasts(
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    """The log and its scoreboard.

    Pending calls are reported separately from wrong ones. A hit rate that
    counted an unelapsed horizon as a miss would understate the method now and
    overstate it later, when those same rows resolve.
    """
    try:
        async with get_session() as session:
            rows = await repository.fetch_recent_forecasts(session, limit=limit)
            board = await repository.fetch_forecast_scoreboard(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return payload_as_numbers(
        {
            "count": len(rows),
            "forecasts": rows,
            "scoreboard": board,
            "horizon_days": forecasting.HORIZON_DAYS,
        }
    )


@router.post("/forecasts/score", summary="Settle every call whose horizon has elapsed")
async def score_forecasts() -> dict[str, Any]:
    """Normally runs on the daily cycle; exposed so a settlement can be forced."""
    now = get_clock().now()
    try:
        return await forecast_service.score_due(today=now.date(), now=now)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc


@router.get("/{fon_kodu}", summary="One fund's path, its peers' path, and its flows")
async def fund_detail(
    fon_kodu: str,
    window: str = Query(
        default=detail_builder.DEFAULT_WINDOW,
        description="Trailing window: 1y, 3y or 5y. An unknown value falls back to 1y.",
    ),
) -> dict[str, Any]:
    """The drill-down behind a radar row.

    Declared last in this module on purpose: ``/{fon_kodu}`` would otherwise
    swallow ``/radar``, ``/splits`` and every other fixed path above it, and the
    failure would be a 404 on a route that plainly exists.
    """
    try:
        payload = await detail_builder.build(
            fon_kodu=fon_kodu.strip().upper(), window=window, today=get_clock().now().date()
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if payload is None:
        raise HTTPException(status_code=404, detail=f"unknown fund {fon_kodu!r}")
    return payload_as_numbers(payload)
