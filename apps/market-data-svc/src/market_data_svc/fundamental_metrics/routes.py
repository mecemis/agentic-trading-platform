"""Read surface for the derived fundamentals layer.

No multiples are served here, and that is deliberate rather than an omission: a
multiple is a fundamental divided by a price, and this table has no price in it.
Serving one would mean picking a price on the server's schedule and handing back
a valuation that quietly ages. The scoring pass owns that pairing.

``as_of`` filters on ``available_from``, so a caller asking about a past date
gets the rows that were public then. On the BIST side that date is an estimate
from statutory deadlines, and every row says so — a caller must be able to tell
a measured date from a modelled one.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from market_data_svc.fundamental_metrics import repository
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/fundamentals", tags=["fundamentals"])

MARKETS = ("bist", "us")


def as_numbers(value: Any) -> Any:
    """NUMERIC arrives as a JSON string through pydantic v2 and every figure here
    is arithmetic on the page. Same guard as the BIST, fund and SEC lanes."""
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


@router.get("/coverage", summary="How much of the derived layer is filled, per market")
async def coverage() -> dict[str, Any]:
    try:
        async with get_session() as session:
            markets = await repository.summary(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return _payload({"markets": markets})


@router.get("/recycled", summary="Tickers whose price series holds more than one company")
async def recycled() -> dict[str, Any]:
    """A delisted US ticker can be reassigned years later, and the price store
    keys history to the tape symbol. Reading such a series whole splices two
    companies together, so the usable start is published rather than buried."""
    try:
        async with get_session() as session:
            rows = await repository.recycled_symbols(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return _payload({"count": len(rows), "symbols": rows})


@router.get("/{market}", summary="Latest comparable row per company in a market")
async def latest(
    market: str,
    as_of: date | None = Query(
        default=None,
        description="Only rows public by this date. Omit for the newest known figures.",
    ),
) -> dict[str, Any]:
    key = market.strip().lower()
    if key not in MARKETS:
        raise HTTPException(status_code=400, detail=f"{market} is not a covered market ({', '.join(MARKETS)})")
    try:
        async with get_session() as session:
            rows = await repository.latest(session, market=key, as_of=as_of)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return _payload({"market": key, "as_of": as_of, "count": len(rows), "companies": rows})


@router.get("/{market}/{symbol}", summary="One company's full period history")
async def company(market: str, symbol: str) -> dict[str, Any]:
    key = market.strip().lower()
    if key not in MARKETS:
        raise HTTPException(status_code=400, detail=f"{market} is not a covered market ({', '.join(MARKETS)})")
    code = symbol.strip().upper()
    try:
        async with get_session() as session:
            rows = await repository.for_symbol(session, market=key, symbol=code)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if not rows:
        raise HTTPException(status_code=404, detail=f"{code} has no derived fundamentals in {key}")
    return _payload({"market": key, "symbol": code, "count": len(rows), "periods": rows})
