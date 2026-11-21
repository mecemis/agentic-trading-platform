"""Earnings-analysis API proxy endpoints.

Thin pass-through to the on-demand preview hosted on llm-research-svc (research
tooling, off the capital path). The earnings agenda calls these.

NOTE: the proxy body model must mirror every downstream request field — fields
missing here are silently dropped, never forwarded. That has bitten this
platform before (an analysis quietly ignoring the requested language).
"""

from __future__ import annotations

from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/earnings-analysis", tags=["earnings-analysis"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None

_QUICK_TIMEOUT = 10.0
#: Safety net only — the downstream enforces the real per-backend budget. Must
#: exceed the SLOWEST backend budget plus slack, or those runs die here as 504s.
_ANALYZE_TIMEOUT = 610.0


def init_earnings_analysis_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


class AnalyzeProxyRequest(BaseModel):
    """Mirrors the downstream AnalyzeRequest field for field."""

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    backend: str | None = Field(default=None, max_length=24)
    language: Literal["en", "tr"] = "en"


async def _forward(method: str, path: str, *, json_body: dict[str, Any] | None, timeout: float) -> Any:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.llm_research}{path}"
    try:
        response = await _http_client.request(method, url, json=json_body, timeout=timeout)
    except httpx.TimeoutException as exc:
        logger.error("earnings_analysis_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="AI analysis timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("earnings_analysis_unreachable", url=url, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="earnings analysis service unreachable"
        ) from exc
    if response.status_code >= 400:
        raise HTTPException(status_code=response.status_code, detail=response.text)
    return response.json()


@router.get("/backends", summary="Available AI backends for the dropdown")
async def backends() -> Any:
    return await _forward("GET", "/earnings-analysis/backends", json_body=None, timeout=_QUICK_TIMEOUT)


@router.post("/{symbol}/analyze", summary="What the market appears to expect from one upcoming report")
async def analyze_symbol(symbol: str, body: AnalyzeProxyRequest | None = None) -> Any:
    payload = (body or AnalyzeProxyRequest()).model_dump()
    return await _forward("POST", f"/earnings-analysis/{symbol}/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT)
