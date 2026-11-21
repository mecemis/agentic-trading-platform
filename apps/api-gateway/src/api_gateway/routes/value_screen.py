"""Value-screen read proxy.

Thin pass-through to market-data-svc. Every filter is declared by name because a
field this module does not name is dropped silently rather than rejected — and
here the dropped field would be ``verdict`` or ``sector``, turning a request for
one slice into the whole ranking with no error anywhere.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, status

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/value-screen", tags=["value-screen"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None
_TIMEOUT = 60.0


def init_value_screen_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize value-screen route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


async def _forward(path: str, *, params: dict[str, Any] | None = None) -> Any:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.market_data}{path}"
    # httpx serialises a None parameter as an EMPTY STRING, which FastAPI then
    # binds as a real value. Dropped here rather than forwarded.
    query = {k: v for k, v in (params or {}).items() if v is not None}
    try:
        response = await _http_client.get(url, params=query or None, timeout=_TIMEOUT)
    except httpx.TimeoutException as exc:
        logger.error("value_screen_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="value screen timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("value_screen_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="market data service unreachable") from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


@router.get("/coverage", summary="What the latest run scored, per market")
async def coverage() -> Any:
    return await _forward("/api/v1/value-screen/coverage")


@router.get("/outcomes", summary="What has been logged, and how much of it has matured")
async def outcomes_summary() -> Any:
    return await _forward("/api/v1/value-screen/outcomes")


@router.get("/{market}/scorecard", summary="Does the ranking actually order companies?")
async def scorecard(market: str) -> Any:
    return await _forward(f"/api/v1/value-screen/{market}/scorecard")


@router.get("/{market}", summary="The ranking for one market")
async def screen(
    market: str,
    as_of: date | None = Query(default=None),
    verdict: str | None = Query(default=None, max_length=16),
    sector: str | None = Query(default=None, max_length=128),
    include_excluded: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=1000),
) -> Any:
    # Declared after /coverage: "coverage" is a plausible market name to a path
    # matcher, and this lane has already paid for a route-order bug once.
    return await _forward(
        f"/api/v1/value-screen/{market}",
        params={
            "as_of": as_of.isoformat() if as_of else None,
            "verdict": verdict,
            "sector": sector,
            "include_excluded": include_excluded,
            "limit": limit,
        },
    )


@router.get("/{market}/{symbol}/detail", summary="Everything one company's case rests on")
async def detail(market: str, symbol: str) -> Any:
    return await _forward(f"/api/v1/value-screen/{market}/{symbol}/detail")


@router.get("/{market}/{symbol}", summary="One company's score history")
async def company(market: str, symbol: str, limit: int = Query(default=60, ge=1, le=500)) -> Any:
    return await _forward(f"/api/v1/value-screen/{market}/{symbol}", params={"limit": limit})
