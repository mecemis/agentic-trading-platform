"""Advisor proxy endpoints for the dashboard's Advisor page.

Thin pass-through to advisor-agent (``uv run advisor serve``, or the runner's
``advisor-agent`` entry). The advisor answers questions about the platform and
reads live status with its own viewer token; this route does not widen that.
The gateway's service token only proves the caller to the advisor (it needs
``read:dashboard``); the advisor never forwards it to the services it reads.

An answer takes tens of seconds on a local model, so the timeout is long. The
advisor validates the request again; the limits here only keep an empty or
oversized question from reaching it.
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/advisor", tags=["advisor"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None

#: Above the slowest local answer seen (45 s) with room for a cold model load.
_ASK_TIMEOUT = 300.0
#: The advisor's own limits (advisor_agent.api).
_MAX_QUESTION_CHARS = 2000
_THREAD_ID = r"^[A-Za-z0-9_-]{1,64}$"
_NOT_RUNNING = "advisor is not running: start it with `uv run advisor serve` (or make run-all)"


def init_advisor_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize advisor route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


class AskProxyRequest(BaseModel):
    question: str = Field(min_length=1, max_length=_MAX_QUESTION_CHARS)
    thread_id: str | None = Field(default=None, pattern=_THREAD_ID)


class ReplyProxyRequest(BaseModel):
    thread_id: str = Field(pattern=_THREAD_ID)
    text: str = Field(min_length=1, max_length=_MAX_QUESTION_CHARS)


async def _forward(path: str, body: dict[str, Any]) -> Any:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.advisor}{path}"
    try:
        response = await _http_client.post(url, json=body, timeout=_ASK_TIMEOUT)
    except httpx.TimeoutException as exc:
        logger.error("advisor_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="the advisor timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("advisor_unreachable", url=url, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=_NOT_RUNNING) from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


@router.post("/ask", summary="Ask the platform advisor a question")
async def ask(request: AskProxyRequest) -> Any:
    return await _forward("/api/v1/advisor/ask", request.model_dump())


@router.post("/reply", summary="Answer the advisor's clarifying question")
async def reply(request: ReplyProxyRequest) -> Any:
    return await _forward("/api/v1/advisor/reply", request.model_dump())
