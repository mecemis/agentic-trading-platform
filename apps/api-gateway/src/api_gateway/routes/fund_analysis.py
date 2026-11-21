"""Fund-analysis API proxy endpoints.

Thin pass-through to the on-demand fund interpretation hosted on
llm-research-svc (research / operator tooling — off the capital path). The
Fonlar pages call these to narrate one fund's evidence, or the rotation between
categories.

The analyze routes carry a long timeout: the downstream gathers context and
makes one synchronous LLM call (up to the slowest backend budget). Because the
whole path is async I/O, awaiting it does not block the gateway event loop.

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

router = APIRouter(prefix="/api/v1/fund-analysis", tags=["fund-analysis"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None

_QUICK_TIMEOUT = 10.0
#: Safety net only — the downstream enforces the real per-backend budget. Must
#: exceed the SLOWEST backend budget plus slack (codex exec runs to 600s), or
#: those runs die here as 504s.
_ANALYZE_TIMEOUT = 610.0


def init_fund_analysis_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize fund-analysis route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


async def _forward(method: str, path: str, *, json_body: dict[str, Any] | None, timeout: float) -> Any:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.llm_research}{path}"
    try:
        response = await _http_client.request(method, url, json=json_body, timeout=timeout)
    except httpx.TimeoutException as exc:
        logger.error("fund_analysis_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="AI analysis timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("fund_analysis_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="fund analysis service unreachable"
        ) from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


class FundAnalyzeProxyRequest(BaseModel):
    """Mirrors the downstream AnalyzeRequest field for field."""

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-analysis AI source override (dashboard dropdown); None = runtime default.
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the backend's own default.
    model: str | None = Field(default=None, max_length=64)
    #: Output language for the AI prose; follows the UI locale.
    language: Literal["en", "tr"] = "en"
    #: Trailing window the measured context is gathered over.
    window: Literal["1y", "3y", "5y"] = "1y"


@router.get("/backends", summary="Available AI backends for the analysis dropdown")
async def backends() -> Any:
    return await _forward("GET", "/fund-analysis/backends", json_body=None, timeout=_QUICK_TIMEOUT)


@router.post("/rotation/analyze", summary="Where money is moving between fund categories")
async def analyze_rotation(body: FundAnalyzeProxyRequest | None = None) -> Any:
    payload = (body or FundAnalyzeProxyRequest()).model_dump()
    logger.info("fund_rotation_proxy_requested", requested_by=payload["requested_by"])
    return await _forward("POST", "/fund-analysis/rotation/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT)


class AllocationProxyRequest(FundAnalyzeProxyRequest):
    """Mirrors the downstream AllocationRequest field for field."""

    goal: str = Field(default="dengeli", min_length=1, max_length=48)
    horizon: str = Field(default="orta", max_length=32)
    allowed: list[str] = Field(default_factory=list, max_length=8)


@router.post("/allocation/analyze", summary="Category weights for a goal — funds chosen elsewhere")
async def propose_allocation(body: AllocationProxyRequest | None = None) -> Any:
    payload = (body or AllocationProxyRequest()).model_dump()
    logger.info("fund_allocation_proxy_requested", goal=payload["goal"], horizon=payload["horizon"])
    return await _forward("POST", "/fund-analysis/allocation/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT)


class ForecastProxyRequest(FundAnalyzeProxyRequest):
    """Mirrors the downstream ForecastRequest field for field."""

    limit: int = Field(default=40, ge=5, le=60)


@router.post("/forecast/analyze", summary="Which funds are best placed from here — logged and scored later")
async def forecast_funds(body: ForecastProxyRequest | None = None) -> Any:
    payload = (body or ForecastProxyRequest()).model_dump()
    logger.info("fund_forecast_proxy_requested", limit=payload["limit"], requested_by=payload["requested_by"])
    return await _forward("POST", "/fund-analysis/forecast/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT)


@router.post("/{fon_kodu}/analyze", summary="What one fund has actually done for the money in it")
async def analyze_fund(fon_kodu: str, body: FundAnalyzeProxyRequest | None = None) -> Any:
    payload = (body or FundAnalyzeProxyRequest()).model_dump()
    logger.info(
        "fund_outlook_proxy_requested",
        fon_kodu=fon_kodu,
        window=payload["window"],
        requested_by=payload["requested_by"],
    )
    return await _forward("POST", f"/fund-analysis/{fon_kodu}/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT)
