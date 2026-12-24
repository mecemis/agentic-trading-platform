"""Market-analysis API proxy endpoints.

Thin pass-through to the on-demand per-pair chart analysis hosted on
llm-research-svc (research / operator tooling — off the capital path). The
dashboard's Markets chart calls these to run one AI read per pair.

The analyze route carries a long timeout: the downstream gathers context and
makes one synchronous LLM call (up to the slowest backend budget). Because the
whole path is async I/O, awaiting it does not block the gateway event loop.

NOTE: the proxy body model must mirror every downstream request field —
fields missing here are silently dropped, never forwarded.
"""

from __future__ import annotations

from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/market-analysis", tags=["market-analysis"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None

_QUICK_TIMEOUT = 10.0
#: Safety net only — the downstream service enforces the real per-call budget
#: (LLM_RESEARCH_LLM_TIMEOUT_S, per attempt, and a call may retry). Kept well
#: above that so slow local or CLI runs do not die here as 504s.
_ANALYZE_TIMEOUT = 610.0


def init_market_analysis_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize market-analysis route dependencies. Called once at startup."""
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
        logger.error("market_analysis_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="AI analysis timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("market_analysis_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="market analysis service unreachable"
        ) from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


class AnalyzeProxyRequest(BaseModel):
    """Operator-initiated analysis request (mirrors the downstream AnalyzeRequest)."""

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-analysis AI source override (dashboard dropdown); None = runtime default.
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the job's pick or the backend's default.
    model: str | None = Field(default=None, max_length=64)
    exchange: str = Field(default="binance", min_length=1, max_length=32)
    #: Chart interval whose computed levels anchor the read (chart parity).
    interval: str = Field(default="1h", max_length=8)
    #: Output language for the AI prose (i18n P2); follows the UI locale.
    language: Literal["en", "tr"] = "en"


@router.get("/backends", summary="Available AI backends for the analysis dropdown")
async def backends() -> Any:
    return await _forward("GET", "/market-analysis/backends", timeout=_QUICK_TIMEOUT)


@router.post("/{symbol}/analyze", summary="Analyze one pair's chart context (direction, levels, zones)")
async def analyze_pair(symbol: str, body: AnalyzeProxyRequest | None = None) -> Any:
    payload = (body or AnalyzeProxyRequest()).model_dump()
    logger.info("market_pair_analysis_proxy_requested", symbol=symbol, requested_by=payload["requested_by"])
    return await _forward("POST", f"/market-analysis/{symbol}/analyze", json_body=payload, timeout=_ANALYZE_TIMEOUT)


class FuseProxyRequest(BaseModel):
    """Operator-initiated fusion request (mirrors the downstream FuseRequest)."""

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the job's pick or the backend's default.
    model: str | None = Field(default=None, max_length=64)
    #: Venue of the fused symbol — decides the accepted symbol shape downstream.
    exchange: str = Field(default="binance", min_length=1, max_length=32)
    technical: dict[str, Any] | None = None
    news: dict[str, Any] | None = None
    bias: dict[str, Any] | None = None
    last_close: float | None = Field(default=None, gt=0.0)
    #: Output language for the AI prose (i18n P2); follows the UI locale.
    language: Literal["en", "tr"] = "en"


@router.post("/{symbol}/fuse", summary="Fuse cached component reads into one directional outlook")
async def fuse_outlook(symbol: str, body: FuseProxyRequest | None = None) -> Any:
    payload = (body or FuseProxyRequest()).model_dump()
    logger.info("outlook_fuse_proxy_requested", symbol=symbol, requested_by=payload["requested_by"])
    return await _forward("POST", f"/market-analysis/{symbol}/fuse", json_body=payload, timeout=_ANALYZE_TIMEOUT)
