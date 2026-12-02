"""Narrative-analysis API proxy endpoints.

Thin pass-through to the on-demand opportunity-analysis feature hosted on
llm-research-svc (research / operator tooling — off the capital path). The
dashboard's Narrative Intel → Opportunities view calls these to run per-token
and whole-set AI analyses.

The analyze routes carry a long timeout: the downstream makes one synchronous
LLM call (up to the slowest backend budget). Because the whole path is async
I/O, awaiting it does not block the gateway event loop.
"""

from __future__ import annotations

from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/narrative-analysis", tags=["narrative-analysis"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None

_QUICK_TIMEOUT = 10.0
#: Safety net only — the downstream service enforces the real per-call budget
#: (LLM_RESEARCH_LLM_TIMEOUT_S, per attempt, and a call may retry). Kept well
#: above that so slow local or CLI runs do not die here as 504s.
_ANALYZE_TIMEOUT = 610.0


def init_narrative_analysis_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize narrative-analysis route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


async def _forward(method: str, path: str, *, json_body: dict[str, Any] | None = None, timeout: float) -> Any:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.llm_research}{path}"
    try:
        response = await _http_client.request(method, url, json=json_body, timeout=timeout)
    except httpx.TimeoutException as exc:
        logger.error("narrative_analysis_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="AI analysis timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("narrative_analysis_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="narrative analysis service unreachable"
        ) from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


class AnalyzeProxyRequest(BaseModel):
    """Operator-initiated analysis request (attributed for the audit trail)."""

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-analysis AI source override (dashboard dropdown); None = runtime default.
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the backend's own default.
    model: str | None = Field(default=None, max_length=64)
    #: Output language for the AI prose (i18n P2); follows the UI locale.
    language: Literal["en", "tr"] = "en"


@router.get("/backends", summary="Available AI backends for the analysis dropdown")
async def backends() -> Any:
    return await _forward("GET", "/narrative-analysis/backends", timeout=_QUICK_TIMEOUT)


@router.post("/opportunities/analyze", summary="Analyze the current opportunity set ('most logical now')")
async def analyze_market(body: AnalyzeProxyRequest | None = None) -> Any:
    payload = (body or AnalyzeProxyRequest()).model_dump()
    logger.info("narrative_market_analysis_proxy_requested", requested_by=payload["requested_by"])
    return await _forward(
        "POST", "/narrative-analysis/opportunities/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT
    )


@router.post("/opportunities/{token_id}/analyze", summary="Analyze one token (AI due-diligence)")
async def analyze_token(token_id: str, body: AnalyzeProxyRequest | None = None) -> Any:
    payload = (body or AnalyzeProxyRequest()).model_dump()
    logger.info("narrative_token_analysis_proxy_requested", token_id=token_id, requested_by=payload["requested_by"])
    return await _forward(
        "POST", f"/narrative-analysis/opportunities/{token_id}/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT
    )


@router.post("/capital-flows/analyze", summary="Analyze the current capital-flow picture")
async def analyze_flows(body: AnalyzeProxyRequest | None = None) -> Any:
    payload = (body or AnalyzeProxyRequest()).model_dump()
    logger.info("narrative_flows_analysis_proxy_requested", requested_by=payload["requested_by"])
    return await _forward(
        "POST", "/narrative-analysis/capital-flows/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT
    )


@router.post("/radar/analyze", summary="Analyze the narrative radar ('where is capital rotating')")
async def analyze_radar(body: AnalyzeProxyRequest | None = None) -> Any:
    payload = (body or AnalyzeProxyRequest()).model_dump()
    logger.info("narrative_radar_analysis_proxy_requested", requested_by=payload["requested_by"])
    return await _forward("POST", "/narrative-analysis/radar/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT)


@router.post("/radar/{narrative_id}/analyze", summary="Analyze one narrative")
async def analyze_narrative(narrative_id: str, body: AnalyzeProxyRequest | None = None) -> Any:
    payload = (body or AnalyzeProxyRequest()).model_dump()
    logger.info(
        "narrative_narrative_analysis_proxy_requested", narrative_id=narrative_id, requested_by=payload["requested_by"]
    )
    return await _forward(
        "POST", f"/narrative-analysis/radar/{narrative_id}/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT
    )


@router.post("/portfolios/analyze", summary="Compare the suggested portfolios ('which fits the regime now')")
async def analyze_portfolios(body: AnalyzeProxyRequest | None = None) -> Any:
    payload = (body or AnalyzeProxyRequest()).model_dump()
    logger.info("narrative_portfolios_analysis_proxy_requested", requested_by=payload["requested_by"])
    return await _forward("POST", "/narrative-analysis/portfolios/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT)


@router.post("/portfolios/{template}/analyze", summary="Analyze one suggested portfolio's construction")
async def analyze_portfolio(template: str, body: AnalyzeProxyRequest | None = None) -> Any:
    payload = (body or AnalyzeProxyRequest()).model_dump()
    logger.info("narrative_portfolio_analysis_proxy_requested", template=template, requested_by=payload["requested_by"])
    return await _forward(
        "POST", f"/narrative-analysis/portfolios/{template}/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT
    )
