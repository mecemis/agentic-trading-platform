"""Read surface for US company facts.

The route that matters is the point-in-time one. ``as_of`` is not a convenience
filter: without it a caller reading a 2019 backtest date gets values restated in
2024, and the resulting edge is an artefact of hindsight rather than a finding.
So the parameter is named on the response, and its absence is reported as
``as_of: null`` rather than left implicit — "the newest known figures" and "what
was public on a date" must never be mistaken for one another.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from market_data_svc.us_fundamentals import repository
from market_data_svc.us_fundamentals.concepts import CONCEPTS
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/us-fundamentals", tags=["us-fundamentals"])


def as_numbers(value: Any) -> Any:
    """NUMERIC arrives as a JSON string through pydantic v2 and every figure
    here is arithmetic on the page. Same guard as the BIST and fund lanes."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: as_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [as_numbers(v) for v in value]
    return value


@router.get("/coverage", summary="How much of the SEC fact store is filled")
async def coverage() -> dict[str, Any]:
    try:
        async with get_session() as session:
            body = await repository.summary(session)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    converted = as_numbers(body)
    assert isinstance(converted, dict)  # noqa: S101 — a mapping in, a mapping out
    return converted


@router.get("/concepts", summary="Canonical roles and the tags that answer them")
async def concepts() -> dict[str, Any]:
    """The priority order is served rather than documented separately: a caller
    building its own derivation needs to apply the same order, and a second copy
    of it in a client would drift from this one."""
    return {"concepts": {name: list(tags) for name, tags in CONCEPTS.items()}}


@router.get("/{symbol}", summary="One company's facts, optionally as of a date")
async def company(
    symbol: str,
    as_of: date | None = Query(
        default=None,
        description="Only facts filed on or before this date. Omit for the newest known figures.",
    ),
    concept: str | None = Query(default=None, description="Canonical role, e.g. revenue, equity, net_income"),
) -> dict[str, Any]:
    """Declared last so it cannot swallow /coverage or /concepts."""
    code = symbol.strip().upper()
    tags = list(CONCEPTS.get(concept, ())) if concept else None
    if concept and not tags:
        raise HTTPException(status_code=400, detail=f"{concept} is not a known concept")
    try:
        async with get_session() as session:
            mapped = await repository.covered_symbols(session)
            cik = next((c for s, c in mapped if s == code), None)
            if cik is None:
                raise HTTPException(status_code=404, detail=f"{code} has no SEC filer mapped in the tracked universe")
            facts = await repository.facts_as_of(session, cik=cik, as_of=as_of, tags=tags)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    converted = as_numbers({"symbol": code, "cik": cik, "as_of": as_of, "concept": concept, "facts": facts})
    assert isinstance(converted, dict)  # noqa: S101
    return converted
