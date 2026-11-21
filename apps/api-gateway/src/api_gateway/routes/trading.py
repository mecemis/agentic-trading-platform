"""Manual trading API proxy — operator buy/sell from the chart.

Forwards to position-sizing-agent's risk-gated manual-order endpoint. The
capital path stays in the sizing agent (risk gate + approved-intent publish
onto the execution chain); the gateway only relays the operator's request and
Authorization header. There is deliberately no order construction here.
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi import status as http_status

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/trading", tags=["trading"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None
_TIMEOUT = 10.0


def init_trading_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Install trading route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


def _auth_headers(request: Request) -> dict[str, str]:
    token = request.headers.get("authorization")
    return {"Authorization": token} if token else {}


@router.post("/manual-order", summary="Operator manual order (risk-gated)")
async def manual_order(request: Request) -> dict[str, Any]:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    body = await request.json()
    url = f"{_urls.position_sizing}/api/v1/manual/order"
    try:
        response = await _http_client.post(url, json=body, headers=_auth_headers(request), timeout=_TIMEOUT)
    except httpx.TimeoutException as exc:
        logger.error("manual_order_downstream_timeout", url=url)
        raise HTTPException(
            status_code=http_status.HTTP_504_GATEWAY_TIMEOUT,
            detail="position-sizing request timed out",
        ) from exc
    except httpx.HTTPError as exc:
        logger.error("manual_order_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(
            status_code=http_status.HTTP_502_BAD_GATEWAY,
            detail="position-sizing service unreachable",
        ) from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    result: dict[str, Any] = response.json()
    return result
