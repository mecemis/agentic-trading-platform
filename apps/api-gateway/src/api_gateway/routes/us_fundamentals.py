"""US company-fundamentals read proxy.

Thin pass-through to market-data-svc, mirroring the BIST and funds proxies. Query
parameters are declared one by one on purpose: a field this module does not name
is silently dropped rather than rejected, and here the dropped field would be
``as_of`` — turning a point-in-time request into one that reads restated figures,
with no error anywhere and a backtest that quietly gains hindsight.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, status

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/us-fundamentals", tags=["us-fundamentals"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None
_TIMEOUT = 30.0


def init_us_fundamentals_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize US fundamentals route dependencies. Called once at startup."""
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
        logger.error("us_fundamentals_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="SEC fact store timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("us_fundamentals_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="market data service unreachable") from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


@router.get("/coverage", summary="How much of the SEC fact store is filled")
async def coverage() -> Any:
    return await _forward("/api/v1/us-fundamentals/coverage")


@router.get("/concepts", summary="Canonical roles and the tags that answer them")
async def concepts() -> Any:
    return await _forward("/api/v1/us-fundamentals/concepts")


@router.get("/{symbol}", summary="One company's facts, optionally as of a date")
async def company(
    symbol: str,
    as_of: date | None = Query(default=None),
    concept: str | None = Query(default=None, max_length=64),
) -> Any:
    # Declared last: "coverage" and "concepts" are plausible ticker shapes.
    # ``as_of`` is the parameter that must never be dropped — see the docstring.
    return await _forward(
        f"/api/v1/us-fundamentals/{symbol}",
        params={"as_of": as_of.isoformat() if as_of else None, "concept": concept},
    )
