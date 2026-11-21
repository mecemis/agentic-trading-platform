"""Watchlist API proxy endpoints.

Thin pass-through to the watchlist feature hosted on market-data-svc
(observation/analytics only — off the capital path). The dashboard adds,
lists, refreshes, and removes watched pairs through these routes; all
price math is computed downstream from stored candles.
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/watchlist", tags=["watchlist"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None

_DOWNSTREAM_TIMEOUT = 15.0


def init_watchlist_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize watchlist route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


async def _forward(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
) -> httpx.Response:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.market_data}{path}"
    try:
        response = await _http_client.request(method, url, params=params, json=json_body, timeout=_DOWNSTREAM_TIMEOUT)
    except httpx.TimeoutException as exc:
        logger.error("watchlist_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="watchlist service timeout") from exc
    except httpx.HTTPError as exc:
        logger.error("watchlist_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="watchlist service unreachable") from exc
    if response.status_code >= 400:
        # Surface the downstream detail (404 no price data, 409 full, 422 bad symbol, ...).
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response


class AddWatchlistProxyRequest(BaseModel):
    """Add a pair to the watchlist (attributed to the operator)."""

    symbol: str = Field(min_length=3, max_length=32)
    exchange: str = Field(default="binance", max_length=32)
    owner: str = Field(default="operator", min_length=1, max_length=64)
    note: str | None = Field(default=None, max_length=500)


@router.post("", summary="Add a pair to the watchlist")
async def add_entry(body: AddWatchlistProxyRequest, response: Response) -> Any:
    downstream = await _forward("POST", "/api/v1/watchlist", json_body=body.model_dump())
    # Preserve the created-vs-existing distinction (201 vs idempotent 200).
    response.status_code = downstream.status_code
    return downstream.json()


@router.get("", summary="List watchlist entries with computed performance")
async def list_entries(
    owner: str = Query(default="operator", min_length=1, max_length=64),
    refresh: bool = Query(default=True),
) -> Any:
    downstream = await _forward("GET", "/api/v1/watchlist", params={"owner": owner, "refresh": refresh})
    return downstream.json()


@router.post("/{entry_id}/refresh", summary="Refresh one watchlist entry")
async def refresh_entry(entry_id: str) -> Any:
    downstream = await _forward("POST", f"/api/v1/watchlist/{entry_id}/refresh")
    return downstream.json()


class UpdateNoteProxyRequest(BaseModel):
    """Set or clear a watchlist entry's note."""

    note: str | None = Field(default=None, max_length=500)


@router.patch("/{entry_id}", summary="Update a watchlist entry's note")
async def update_note(entry_id: str, body: UpdateNoteProxyRequest) -> Any:
    downstream = await _forward("PATCH", f"/api/v1/watchlist/{entry_id}", json_body=body.model_dump())
    return downstream.json()


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Remove a watchlist entry")
async def remove_entry(entry_id: str) -> Response:
    await _forward("DELETE", f"/api/v1/watchlist/{entry_id}")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
