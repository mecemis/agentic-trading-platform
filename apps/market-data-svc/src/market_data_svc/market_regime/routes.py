"""Read surface for the market-regime layer.

The risk budget is the point of this surface, so it is served with its reasoning
rather than as a bare number: a multiplier a reader cannot interrogate is a
number they will either follow blindly or ignore entirely.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from market_data_svc.market_regime import repository
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/market-regime", tags=["market-regime"])

MARKETS = ("bist", "us")


def as_numbers(value: Any) -> Any:
    """NUMERIC arrives as a JSON string through pydantic v2. ``None`` stays
    ``None``: an unmeasured input must not read as zero."""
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


@router.get("", summary="The latest regime read for every market")
async def latest() -> dict[str, Any]:
    try:
        async with get_session() as session:
            rows = await repository.latest(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return _payload({"markets": rows})


@router.get("/{market}", summary="One market's regime history")
async def history(
    market: str,
    limit: int = Query(default=180, ge=1, le=1000),
) -> dict[str, Any]:
    key = market.strip().lower()
    if key not in MARKETS:
        raise HTTPException(status_code=400, detail=f"{market} is not a covered market ({', '.join(MARKETS)})")
    try:
        async with get_session() as session:
            rows = await repository.history(session, market=key, limit=limit)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    return _payload({"market": key, "count": len(rows), "days": rows})
