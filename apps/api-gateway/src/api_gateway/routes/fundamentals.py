"""Derived-fundamentals read proxy.

Thin pass-through to market-data-svc. The parameter that must never be dropped
here is ``as_of``: silently lost, a request for what was public on a past date
returns today's figures instead, and a backtest built on it gains hindsight with
no error anywhere.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, status

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/fundamentals", tags=["fundamentals"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None
_TIMEOUT = 60.0


def init_fundamentals_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize fundamentals route dependencies. Called once at startup."""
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
        logger.error("fundamentals_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="fundamentals timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("fundamentals_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="market data service unreachable") from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


@router.get("/coverage", summary="How much of the derived layer is filled, per market")
async def coverage() -> Any:
    return await _forward("/api/v1/fundamentals/coverage")


@router.get("/recycled", summary="Tickers whose price series holds more than one company")
async def recycled() -> Any:
    return await _forward("/api/v1/fundamentals/recycled")


@router.get("/{market}", summary="Latest comparable row per company in a market")
async def latest(market: str, as_of: date | None = Query(default=None)) -> Any:
    # Declared after the fixed routes: "coverage" and "recycled" are plausible
    # market names to a path matcher.
    return await _forward(
        f"/api/v1/fundamentals/{market}",
        params={"as_of": as_of.isoformat() if as_of else None},
    )


@router.get("/{market}/{symbol}", summary="One company's full period history")
async def company(market: str, symbol: str) -> Any:
    return await _forward(f"/api/v1/fundamentals/{market}/{symbol}")
