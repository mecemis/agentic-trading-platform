"""BIST read proxy.

Thin pass-through to market-data-svc, mirroring the funds proxy. Query
parameters are declared one by one on purpose: a field this module does not
name is silently dropped rather than rejected, and this lane has already paid
for that once — an unforwarded filter turned "everything" into "the empty
category" with no error anywhere.
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, status

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/bist", tags=["bist"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None
_TIMEOUT = 30.0


def init_bist_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize BIST route dependencies. Called once at startup."""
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
        logger.error("bist_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="BIST data timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("bist_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="market data service unreachable") from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


@router.get("/coverage", summary="How much of Borsa İstanbul is stored")
async def coverage() -> Any:
    return await _forward("/api/v1/bist/coverage")


@router.get("/board", summary="Every traded line with its last session and daily move")
async def board(limit: int = Query(default=1000, ge=1, le=2000)) -> Any:
    return await _forward("/api/v1/bist/board", params={"limit": limit})


@router.get("/financials/coverage", summary="How much of the statement store is filled")
async def financials_coverage() -> Any:
    return await _forward("/api/v1/bist/financials/coverage")


@router.get("/{ticker}/financials", summary="One company's stored statement lines")
async def share_financials(
    ticker: str,
    kalemler: str | None = Query(default=None, max_length=256),
) -> Any:
    # ``kalemler`` is named because an unforwarded filter is what this module's
    # docstring is about: dropped silently, it turns a filtered request into an
    # unfiltered one with no error anywhere.
    return await _forward(f"/api/v1/bist/{ticker}/financials", params={"kalemler": kalemler})


@router.get("/{ticker}", summary="One share's stored history")
async def share(ticker: str, window: str = Query(default="1y", max_length=4)) -> Any:
    # Declared last: "coverage" and "board" are plausible ticker shapes.
    return await _forward(f"/api/v1/bist/{ticker}", params={"window": window})
