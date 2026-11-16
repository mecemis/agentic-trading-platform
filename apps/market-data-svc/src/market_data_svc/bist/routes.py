"""Read surface for the BIST lane."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from market_data_svc.bist import repository
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/bist", tags=["bist"])

#: Trailing windows the series endpoint accepts, in days.
_WINDOWS = {"1m": 31, "3m": 93, "1y": 366, "3y": 1096, "5y": 1827}
DEFAULT_WINDOW = "1y"


def as_numbers(value: Any) -> Any:
    """NUMERIC arrives as a JSON string through pydantic v2, and every one of
    these columns is arithmetic on the page. The fund lane shipped a screen of
    dashes to exactly this before it was caught by a screenshot."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: as_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [as_numbers(v) for v in value]
    return value


def payload_as_numbers(payload: dict[str, Any]) -> dict[str, Any]:
    """:func:`as_numbers` over a response body, keeping the route's return type."""
    converted = as_numbers(payload)
    assert isinstance(converted, dict)  # noqa: S101 — a mapping in, a mapping out
    return converted


@router.get("/coverage", summary="How much of Borsa İstanbul is stored")
async def coverage() -> dict[str, Any]:
    """Zeroes on an empty store: "how much is there" has a true answer when the
    answer is none, and that is what an operator watching a backfill asks."""
    try:
        async with get_session() as session:
            row = await repository.coverage(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return payload_as_numbers(
        {
            "sirketler": row.get("sirketler") or 0,
            "islem_goren": row.get("islem_goren") or 0,
            "satirlar": row.get("satirlar") or 0,
            "seanslar": row.get("seanslar") or 0,
            "ilk": row.get("ilk"),
            "son": row.get("son"),
        }
    )


@router.get("/board", summary="Every traded line with its last session and daily move")
async def board(limit: int = Query(default=1000, ge=1, le=2000)) -> dict[str, Any]:
    """The scan. Refuses rather than serving an empty list: no rows and "the
    first cycle has not finished" are indistinguishable to a client, and only
    one of them needs acting on."""
    try:
        async with get_session() as session:
            rows = await repository.fetch_board(session, limit=limit)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if not rows:
        raise HTTPException(
            status_code=503,
            detail="no BIST session stored yet — the ingest cycle has not completed",
        )
    return payload_as_numbers({"count": len(rows), "shares": rows})


@router.get("/financials/coverage", summary="How much of the statement store is filled")
async def financials_coverage() -> dict[str, Any]:
    """Declared before the ``/{ticker}`` route below. A single-segment parameter
    would not have swallowed a two-segment path, but the fund lane's route-order
    bug was cheap to avoid and expensive to find, so the order is deliberate."""
    try:
        async with get_session() as session:
            summary = await repository.financial_summary(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return payload_as_numbers(summary)


@router.get("/{ticker}/financials", summary="One company's stored statement lines")
async def share_financials(
    ticker: str,
    kalemler: str | None = Query(
        default=None,
        description="Comma-separated İş Yatırım item codes (e.g. 3C,3D,2N). All lines when omitted.",
    ),
) -> dict[str, Any]:
    """Raw stored lines, cumulative from January exactly as the source reports
    them. Nothing here converts a half-year figure into a quarter — that is the
    derived-metrics layer's job, and serving a silently converted number under
    the source's own item code would make the two impossible to tell apart."""
    code = ticker.strip().upper()
    wanted = [part.strip().upper() for part in kalemler.split(",") if part.strip()] if kalemler else None
    try:
        async with get_session() as session:
            instrument = await repository.fetch_instrument(session, ticker=code)
            if instrument is None:
                raise HTTPException(status_code=404, detail=f"{code} is not a stored BIST line")
            lines = await repository.fetch_statement(session, ticker=code, kalemler=wanted)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return payload_as_numbers(
        {
            "ticker": code,
            "sektor": instrument.get("sektor"),
            "mali_grup": instrument.get("mali_grup"),
            "kumulatif": True,
            "lines": lines,
        }
    )


@router.get("/{ticker}", summary="One share's stored history")
async def share(
    ticker: str,
    window: str = Query(default=DEFAULT_WINDOW, description="1m, 3m, 1y, 3y or 5y"),
) -> dict[str, Any]:
    """Declared last so it cannot swallow /coverage or /board."""
    code = ticker.strip().upper()
    days = _WINDOWS.get(window, _WINDOWS[DEFAULT_WINDOW])
    since = get_clock().now().date() - timedelta(days=days)
    try:
        async with get_session() as session:
            instrument = await repository.fetch_instrument(session, ticker=code)
            if instrument is None:
                raise HTTPException(status_code=404, detail=f"{code} is not a stored BIST line")
            series = await repository.fetch_series(session, ticker=code, since=since)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return payload_as_numbers(
        {
            "share": instrument,
            "window": window if window in _WINDOWS else DEFAULT_WINDOW,
            "since": since,
            "series": series,
        }
    )
