"""HTTP API for the value-screen analyses.

Mounted on llm-research-svc, proxied by the api-gateway. Synchronous by design:
one request -> context gather -> one structured LLM call -> one validated read.
No queue, no persistence; a re-click regenerates, and the dashboard's shared
analysis shell caches the result client-side like every other analysis here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language
from llm_research_svc.value_analysis.analyzer import ValueAnalyzer
from llm_research_svc.value_analysis.context import ValueContextBuilder, ValueContextError
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/value-analysis", tags=["value-analysis"])

MARKETS = ("bist", "us")


@dataclass
class ValueAnalysisContext:
    """Runtime dependencies for the endpoints."""

    builder: ValueContextBuilder
    analyzer: ValueAnalyzer | None
    default_backend: str
    models: dict[str, list[str]] = field(default_factory=dict)
    allowed_backends: tuple[str, ...] = ()


_ctx: ValueAnalysisContext | None = None


def init_value_analysis_api(ctx: ValueAnalysisContext) -> None:
    """Install the runtime context. Called once during service startup."""
    global _ctx  # noqa: PLW0603 — module singleton, mirrors the sibling features
    _ctx = ctx


def _get_ctx() -> ValueAnalysisContext:
    if _ctx is None:
        raise HTTPException(status_code=503, detail="value analysis not initialized")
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
        "models": ctx.models,
        "available": ctx.analyzer is not None,
    }


@router.post("/{market}/{symbol}/analyze", summary="Is this company cheap for a reason?")
async def analyze(market: str, symbol: str, body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    if ctx.analyzer is None:
        raise HTTPException(status_code=503, detail="AI analysis backend unavailable")
    req = body or AnalyzeRequest()
    if req.backend is not None and req.backend not in ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {req.backend!r} not available; available: {list(ctx.allowed_backends)}",
        )

    key = market.strip().lower()
    if key not in MARKETS:
        raise HTTPException(status_code=400, detail=f"{market} is not a covered market ({', '.join(MARKETS)})")

    try:
        context = await ctx.builder.build(market=key, symbol=symbol)
    except ValueContextError as exc:
        message = str(exc)
        # "not in the screen" is a 404; the screen not having run yet is a 503,
        # and that one resolves itself.
        raise HTTPException(status_code=404 if "not in the" in message else 503, detail=message) from exc

    try:
        return await ctx.analyzer.analyze(context, backend=req.backend, language=req.language)
    except Exception as exc:  # noqa: BLE001 — surface backend failures as 502
        logger.exception("value_read_failed", market=key, symbol=symbol)
        raise HTTPException(status_code=502, detail=f"analysis failed: {exc}") from exc
