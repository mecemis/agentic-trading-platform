"""News API proxy endpoints.

Thin pass-through to the news feature hosted on llm-research-svc (research /
operator tooling — off the capital path). The dashboard reads articles per
chart pair and queues manual AI analyses through these routes.
"""

from __future__ import annotations

from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/news", tags=["news"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None

_DOWNSTREAM_TIMEOUT = 15.0
#: Synchronous synthesis makes one LLM call — safety net only; the downstream
#: enforces the real per-call budget (LLM_RESEARCH_LLM_TIMEOUT_S, per attempt).
_SYNTHESIS_TIMEOUT = 610.0


def init_news_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize news route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


async def _forward(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    timeout: float | None = None,
) -> Any:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.llm_research}{path}"
    try:
        response = await _http_client.request(
            method, url, params=params, json=json_body, timeout=timeout or _DOWNSTREAM_TIMEOUT
        )
    except httpx.TimeoutException as exc:
        logger.error("news_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="news service timeout") from exc
    except httpx.HTTPError as exc:
        logger.error("news_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="news service unreachable") from exc
    if response.status_code >= 400:
        # Surface the downstream detail (404 article not found, 503 no LLM, ...).
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


class AnalyzeProxyRequest(BaseModel):
    """Operator-initiated analysis request (attributed for the audit trail)."""

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-analysis AI source override (dashboard dropdown); None = runtime control.
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the job's pick or the backend's default.
    model: str | None = Field(default=None, max_length=64)
    #: Output language for the AI prose (i18n P2); follows the UI locale.
    language: Literal["en", "tr"] = "en"


class SynthesizeProxyRequest(BaseModel):
    """Operator-initiated synthesis request (mirrors the downstream SynthesizeRequest)."""

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-analysis AI source override (dashboard dropdown); None = runtime control.
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the job's pick or the backend's default.
    model: str | None = Field(default=None, max_length=64)
    window_hours: int = Field(default=48, ge=1, le=168)
    max_articles: int = Field(default=15, ge=3, le=25)
    #: Output language for the AI prose (i18n P2); follows the UI locale.
    language: Literal["en", "tr"] = "en"


@router.get("/backends", summary="AI sources and models a news window may pick from")
async def backends(job: Literal["analysis", "synthesis"] = Query(default="analysis")) -> Any:
    """``job=analysis`` is the article window, ``job=synthesis`` the news summary."""
    return await _forward("GET", "/news/backends", params={"job": job})


@router.post("/synthesis/{symbol}", summary="Synthesize the recent news flow for one asset (combined lean)")
async def synthesize_news(symbol: str, body: SynthesizeProxyRequest | None = None) -> Any:
    payload = (body or SynthesizeProxyRequest()).model_dump()
    logger.info("news_synthesis_proxy_requested", symbol=symbol, requested_by=payload["requested_by"])
    return await _forward("POST", f"/news/synthesis/{symbol}", json_body=payload, timeout=_SYNTHESIS_TIMEOUT)


@router.get("/articles", summary="List news articles for a pair/asset")
async def list_articles(
    symbol: str | None = Query(default=None),
    include_broad: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    before: str | None = Query(default=None),
) -> Any:
    params: dict[str, Any] = {"include_broad": include_broad, "limit": limit}
    if symbol is not None:
        params["symbol"] = symbol
    if before is not None:
        params["before"] = before
    return await _forward("GET", "/news/articles", params=params)


@router.get("/articles/{article_id}", summary="Article detail with mappings and analyses")
async def get_article(article_id: str) -> Any:
    return await _forward("GET", f"/news/articles/{article_id}")


@router.post(
    "/articles/{article_id}/analyze",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue a manual AI analysis for an article",
)
async def request_analysis(article_id: str, body: AnalyzeProxyRequest | None = None) -> Any:
    payload = (body or AnalyzeProxyRequest()).model_dump()
    logger.info("news_analysis_proxy_requested", article_id=article_id, requested_by=payload["requested_by"])
    return await _forward("POST", f"/news/articles/{article_id}/analyze", json_body=payload)


@router.get("/analyses/{analysis_id}", summary="Poll one AI analysis")
async def get_analysis(analysis_id: str) -> Any:
    return await _forward("GET", f"/news/analyses/{analysis_id}")


@router.post("/analyses/{analysis_id}/cancel", summary="Cancel a queued/running AI analysis")
async def cancel_analysis(analysis_id: str) -> Any:
    logger.info("news_analysis_cancel_proxy_requested", analysis_id=analysis_id)
    return await _forward("POST", f"/news/analyses/{analysis_id}/cancel")


class FeedbackProxyRequest(BaseModel):
    """Operator verdict, attributed for the review trail."""

    verdict: str = Field(pattern="^(correct|incorrect)$")
    note: str = Field(default="", max_length=2000)
    submitted_by: str = Field(default="operator", min_length=1, max_length=64)


@router.post("/articles/{article_id}/assets/{asset}/feedback", summary="Flag a mapping as correct/incorrect")
async def submit_mapping_feedback(article_id: str, asset: str, body: FeedbackProxyRequest) -> Any:
    return await _forward("POST", f"/news/articles/{article_id}/assets/{asset}/feedback", json_body=body.model_dump())


@router.post("/analyses/{analysis_id}/feedback", summary="Flag an analysis direction as correct/incorrect")
async def submit_analysis_feedback(analysis_id: str, body: FeedbackProxyRequest) -> Any:
    return await _forward("POST", f"/news/analyses/{analysis_id}/feedback", json_body=body.model_dump())


@router.get("/feedback", summary="Recent operator feedback")
async def list_feedback(limit: int = Query(default=100, ge=1, le=500)) -> Any:
    return await _forward("GET", "/news/feedback", params={"limit": limit})


@router.get("/publishers", summary="Per-publisher reliability signals")
async def publisher_stats() -> Any:
    return await _forward("GET", "/news/publishers")


@router.get("/calibration", summary="AI-confidence calibration vs realized returns")
async def calibration_summary() -> Any:
    return await _forward("GET", "/news/calibration")


@router.get("/status", summary="News ingestion/ops status")
async def news_status() -> Any:
    return await _forward("GET", "/news/status")
