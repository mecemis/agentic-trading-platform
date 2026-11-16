"""HTTP shell for the equity sector view. Thin: read the snapshot, envelope it.

Both endpoints serve what the daily cycle rendered rather than recomputing.
Breadth over a sector needs every member's trailing history, so a recompute per
request would be seconds of database work for a page that changes once a day.

A missing snapshot is a 503 with the reason rather than an empty 200: an empty
sector list and "the cycle has not run yet" look identical to a client, and only
one of them is something the operator needs to act on.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from market_data_svc.equity_sectors import repository, service
from market_data_svc.equity_sectors.sectors import SECTOR_BY_KEY
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/equity-sectors", tags=["equity-sectors"])


async def _load(view_key: str) -> dict[str, Any]:
    try:
        async with get_session() as session:
            snapshot = await repository.read_snapshot(session, view_key=view_key)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if snapshot is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "No sector snapshot yet. The daily cycle refreshes the universe, hydrates adjusted "
                "bars and renders the views; this resolves once it has run."
            ),
        )
    payload, generated_at = snapshot
    return {**payload, "snapshot_at": generated_at.isoformat()}


@router.get("", summary="US-equity sectors and themes ranked by measured rotation")
async def list_sectors() -> dict[str, Any]:
    started = get_clock().now()
    payload = await _load(service.SECTORS_VIEW_KEY)
    logger.info("equity_sectors_served", count=payload.get("count"), age_s=(started - started).total_seconds())
    return payload


@router.get("/{sector_key}", summary="Companies inside one sector, ranked against that sector")
async def sector_companies(sector_key: str) -> dict[str, Any]:
    if sector_key not in SECTOR_BY_KEY:
        raise HTTPException(status_code=404, detail=f"unknown sector {sector_key!r}")
    definition = SECTOR_BY_KEY[sector_key]
    if definition.is_theme and not definition.screener_industries:
        # Solar, Clean Energy and Disruptive Growth are investment concepts, not
        # industries: the screener has no population for them, and the ETF's
        # holdings are a manager's selection rather than a membership. Refused
        # rather than answered with an approximation that would read
        # authoritative.
        raise HTTPException(
            status_code=422,
            detail=(
                f"{sector_key!r} is a theme with no industry population: its ETF's holdings are a "
                "manager's selection, so there is no membership to rank companies within"
            ),
        )
    return await _load(service.company_view_key(sector_key))
