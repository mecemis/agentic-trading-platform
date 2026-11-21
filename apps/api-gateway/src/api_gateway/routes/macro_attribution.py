"""Macro-attribution read proxy.

Thin pass-through to market-data-svc. Every parameter is declared by name: a
field this module does not name is dropped silently rather than rejected, and
here the dropped one would be ``sessions``, turning a request to explain the
last month into a request for the default week with no error anywhere.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, status

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/macro-attribution", tags=["macro-attribution"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None
_TIMEOUT = 60.0


def init_macro_attribution_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize macro-attribution route dependencies. Called once at startup."""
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
        logger.error("macro_attribution_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="macro attribution timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("macro_attribution_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="market data service unreachable") from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


@router.get("/{symbol}", summary="Split a share's recent move into macro and company-specific")
async def explain(
    symbol: str,
    sessions: int | None = Query(default=None, ge=1, le=60),
    as_of: date | None = Query(default=None),
) -> Any:
    return await _forward(
        f"/api/v1/macro-attribution/{symbol}",
        params={"sessions": sessions, "as_of": as_of.isoformat() if as_of else None},
    )
