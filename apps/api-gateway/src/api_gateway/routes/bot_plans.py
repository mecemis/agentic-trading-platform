"""Bot-plan API proxy endpoints.

Thin pass-through to the chart-bot plan proposals hosted on llm-research-svc
(research / operator tooling — off the capital path). The dashboard's Markets
chart calls these to generate laddered plan cards; nothing executes here or
downstream — execution belongs to chart-bot-svc after operator activation.

The propose route carries a long timeout: the downstream gathers context and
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

router = APIRouter(prefix="/api/v1/bot-plans", tags=["bot-plans"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None

_QUICK_TIMEOUT = 10.0
#: Safety net only — the downstream service enforces the real per-backend
#: budget (ollama/cloudflare 120s, codex exec 600s). Must exceed the SLOWEST
#: backend budget plus slack, or codex runs die here as 504s at 130s.
_PROPOSE_TIMEOUT = 610.0


def init_bot_plan_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize bot-plan route dependencies. Called once at startup."""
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
        logger.error("bot_plan_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="plan proposal timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("bot_plan_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="bot plan service unreachable") from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


class ProposeProxyRequest(BaseModel):
    """Operator-initiated plan proposal (mirrors the downstream ProposeRequest)."""

    template: str = Field(default="zone_accumulate", max_length=32)
    risk_profile: str = Field(default="balanced", max_length=16)
    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-proposal AI source override (dashboard dropdown); None = runtime default.
    backend: str | None = Field(default=None, max_length=24)
    exchange: str = Field(default="binance", min_length=1, max_length=32)
    #: Chart interval whose computed levels anchor the ladder (chart parity).
    interval: str = Field(default="1h", max_length=8)
    #: Cached dashboard AI reads, forwarded as extra evidence (never re-run downstream).
    technical: dict[str, Any] | None = None
    news: dict[str, Any] | None = None
    fused: dict[str, Any] | None = None
    #: Output language for the AI prose (i18n P2); follows the UI locale.
    language: Literal["en", "tr"] = "en"


@router.get("/catalog", summary="Templates, risk profiles and presets for the bot cards")
async def catalog() -> Any:
    return await _forward("GET", "/bot-plans/catalog", timeout=_QUICK_TIMEOUT)


class AutoProposeProxyRequest(BaseModel):
    """AI-decides proposal (mirrors the downstream AutoProposeRequest — no template)."""

    risk_profile: str = Field(default="balanced", max_length=16)
    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    backend: str | None = Field(default=None, max_length=24)
    exchange: str = Field(default="binance", min_length=1, max_length=32)
    interval: str = Field(default="1h", max_length=8)
    technical: dict[str, Any] | None = None
    news: dict[str, Any] | None = None
    fused: dict[str, Any] | None = None
    #: Output language for the AI prose (i18n P2); follows the UI locale.
    language: Literal["en", "tr"] = "en"


@router.post("/{symbol}/propose", summary="Propose one validated laddered plan for a pair")
async def propose(symbol: str, body: ProposeProxyRequest | None = None) -> Any:
    payload = (body or ProposeProxyRequest()).model_dump()
    logger.info(
        "bot_plan_proxy_requested",
        symbol=symbol,
        template=payload["template"],
        risk_profile=payload["risk_profile"],
        requested_by=payload["requested_by"],
    )
    return await _forward("POST", f"/bot-plans/{symbol}/propose", json_body=payload, timeout=_PROPOSE_TIMEOUT)


@router.post("/{symbol}/auto", summary="AI-decides: pick the strategy, then propose a plan")
async def auto_propose(symbol: str, body: AutoProposeProxyRequest | None = None) -> Any:
    payload = (body or AutoProposeProxyRequest()).model_dump()
    logger.info(
        "bot_plan_auto_proxy_requested",
        symbol=symbol,
        risk_profile=payload["risk_profile"],
        requested_by=payload["requested_by"],
    )
    # Two downstream LLM calls (select + propose) — same generous budget.
    return await _forward("POST", f"/bot-plans/{symbol}/auto", json_body=payload, timeout=_PROPOSE_TIMEOUT)
