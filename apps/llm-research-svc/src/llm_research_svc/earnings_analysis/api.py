"""HTTP API for the earnings preview.

Mounted on llm-research-svc, proxied by the api-gateway. Synchronous by design:
one request -> context gather -> one structured LLM call -> one validated read.
No queue, no persistence; a re-click regenerates, and the dashboard's shared
analysis shell caches the result client-side like every other analysis here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from llm_research_svc.earnings_analysis.analyzer import EarningsAnalyzer
from llm_research_svc.earnings_analysis.context import EarningsContextBuilder, EarningsContextError
from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/earnings-analysis", tags=["earnings-analysis"])


@dataclass
class EarningsAnalysisContext:
    """Runtime dependencies for the endpoints."""

    builder: EarningsContextBuilder
    analyzer: EarningsAnalyzer | None
    default_backend: str
    allowed_backends: tuple[str, ...] = ()


_ctx: EarningsAnalysisContext | None = None


def init_earnings_analysis_api(ctx: EarningsAnalysisContext) -> None:
    """Install the runtime context. Called once during service startup."""
    global _ctx  # noqa: PLW0603 — module singleton, mirrors the sibling features
    _ctx = ctx


def _get_ctx() -> EarningsAnalysisContext:
    if _ctx is None:
        raise HTTPException(status_code=503, detail="earnings analysis not initialized")
    return _ctx


class AnalyzeRequest(BaseModel):
    """Operator-initiated analysis request.

    Every field here must be mirrored by the api-gateway proxy model — fields
    missing there are silently dropped, which has bitten this platform before.
    """

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    backend: str | None = Field(default=None, max_length=24)
    language: Language = DEFAULT_LANGUAGE


@router.get("/backends", summary="Available AI backends for the dropdown")
async def backends() -> dict[str, Any]:
    ctx = _get_ctx()
    return {
        "backends": list(ctx.allowed_backends),
        "default": ctx.default_backend,
        "available": ctx.analyzer is not None,
    }


@router.post("/{symbol}/analyze", summary="What the market appears to expect from one upcoming report")
async def analyze_symbol(symbol: str, body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    if ctx.analyzer is None:
        raise HTTPException(status_code=503, detail="AI analysis backend unavailable")
    req = body or AnalyzeRequest()
    if req.backend is not None and req.backend not in ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {req.backend!r} not available; available: {list(ctx.allowed_backends)}",
        )

    ticker = symbol.strip().upper()
    try:
        context = await ctx.builder.build(ticker)
    except EarningsContextError as exc:
        message = str(exc)
        # Not being on the agenda is a 404 about this company; the agenda itself
        # being unreachable is a 503 about the platform.
        raise HTTPException(status_code=404 if "no scheduled report" in message else 503, detail=message) from exc

    try:
        return await ctx.analyzer.analyze(context, backend=req.backend, language=req.language)
    except Exception as exc:  # noqa: BLE001 — surface backend failures as 502
        logger.exception("earnings_preview_failed", symbol=ticker)
        raise HTTPException(status_code=502, detail=f"analysis failed: {_describe(exc)}") from exc


def _describe(exc: Exception) -> str:
    """Never render a failure as an empty string.

    ``TimeoutError`` carries no message, so the obvious f-string produces
    "analysis failed: " with nothing after it — which reads as a broken service
    rather than as a slow backend. The type name is the least we can say.
    """
    text = str(exc).strip()
    return text or f"{type(exc).__name__} (no message)"
