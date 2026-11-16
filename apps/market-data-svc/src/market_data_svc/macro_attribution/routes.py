"""Read surface for macro attribution.

Served with the uncertainty attached. Every beta ships beside its standard error
and a ``measured`` flag, because the interesting case — an oil beta on a
petrochemical company — is usually the one that is NOT distinguishable from
zero, and a surface that returns the number alone invites the page to print it
as a finding.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from market_data_svc.macro_attribution import builder, regression, repository
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/macro-attribution", tags=["macro-attribution"])

#: Ceiling on the explained window, so a caller cannot ask for a year of
#: sessions and pull the whole price history through the response.
MAX_SESSIONS = 60


def as_numbers(value: Any) -> Any:
    """NUMERIC arrives as a JSON string through pydantic v2. ``None`` stays
    ``None``: an unmeasured beta must not read as zero exposure."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: as_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [as_numbers(v) for v in value]
    return value


@router.get("/{symbol}", summary="Split a share's recent move into macro and company-specific")
async def explain(
    symbol: str,
    sessions: int = Query(default=builder.RECENT_SESSIONS, ge=1, le=MAX_SESSIONS),
    as_of: date | None = Query(default=None),
) -> dict[str, Any]:
    try:
        async with get_session() as session:
            effective = as_of or await repository.latest_as_of(session)
            if effective is None:
                # No betas have ever been computed. Distinct from "this company
                # could not be fitted", which the payload reports as a reason.
                raise HTTPException(status_code=404, detail="No factor betas have been computed yet")
            report = await builder.explain(session, symbol=symbol.strip().upper(), as_of=effective, sessions=sessions)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    converted = as_numbers(report)
    assert isinstance(converted, dict)  # noqa: S101 — a mapping in, a mapping out
    return converted


@router.get("", summary="Every measured beta for one window")
async def betas(
    window: int = Query(default=regression.SHORT_WINDOW),
    as_of: date | None = Query(default=None),
) -> dict[str, Any]:
    if window not in (regression.SHORT_WINDOW, regression.LONG_WINDOW):
        raise HTTPException(
            status_code=400,
            detail=f"window must be {regression.SHORT_WINDOW} or {regression.LONG_WINDOW}",
        )
    try:
        async with get_session() as session:
            effective = as_of or await repository.latest_as_of(session)
            if effective is None:
                return {"as_of": None, "window_sessions": window, "rows": []}
            rows = await repository.betas_at(session, as_of=effective, window_sessions=window)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    converted = as_numbers({"as_of": effective, "window_sessions": window, "rows": rows})
    assert isinstance(converted, dict)  # noqa: S101 — a mapping in, a mapping out
    return converted
