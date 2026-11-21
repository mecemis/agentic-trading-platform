"""Market-regime read proxy.

Thin pass-through to market-data-svc. The regime row is what tells a reader how
much of the value screen's ranking to act on, so it travels with its reasoning
intact — the ``risk_budget_reason`` field is as much the payload as the number.
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, status

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/market-regime", tags=["market-regime"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None
_TIMEOUT = 30.0


def init_market_regime_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize market-regime route dependencies. Called once at startup."""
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
        logger.error("market_regime_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="market regime timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("market_regime_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="market data service unreachable") from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


@router.get("", summary="The latest regime read for every market")
async def latest() -> Any:
    return await _forward("/api/v1/market-regime")


@router.get("/{market}", summary="One market's regime history")
async def history(market: str, limit: int = Query(default=180, ge=1, le=1000)) -> Any:
    return await _forward(f"/api/v1/market-regime/{market}", params={"limit": limit})
