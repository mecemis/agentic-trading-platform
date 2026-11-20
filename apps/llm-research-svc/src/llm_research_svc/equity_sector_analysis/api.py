"""HTTP API for the equity sector analyses.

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

from llm_research_svc.equity_sector_analysis.analyzer import EquitySectorAnalyzer
from llm_research_svc.equity_sector_analysis.context import (
    EquitySectorContextBuilder,
    EquitySectorContextError,
)
from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/equity-sector-analysis", tags=["equity-sector-analysis"])


@dataclass
class EquitySectorAnalysisContext:
    """Runtime dependencies for the endpoints."""

    builder: EquitySectorContextBuilder
    analyzer: EquitySectorAnalyzer | None
    default_backend: str
    allowed_backends: tuple[str, ...] = ()


_ctx: EquitySectorAnalysisContext | None = None


def init_equity_sector_analysis_api(ctx: EquitySectorAnalysisContext) -> None:
    """Install the runtime context. Called once during service startup."""
    global _ctx  # noqa: PLW0603 — module singleton, mirrors the sibling features
    _ctx = ctx


def _get_ctx() -> EquitySectorAnalysisContext:
    if _ctx is None:
        raise HTTPException(status_code=503, detail="equity sector analysis not initialized")
    return _ctx


class AnalyzeRequest(BaseModel):
    """Operator-initiated analysis request.

    Every field here must be mirrored by the api-gateway proxy model — fields
    missing there are silently dropped, which has bitten this platform before.
    """

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    backend: str | None = Field(default=None, max_length=24)
    language: Language = DEFAULT_LANGUAGE


def _require_analyzer(ctx: EquitySectorAnalysisContext) -> EquitySectorAnalyzer:
    if ctx.analyzer is None:
        raise HTTPException(status_code=503, detail="AI analysis backend unavailable")
    return ctx.analyzer


def _validate_backend(ctx: EquitySectorAnalysisContext, backend: str | None) -> None:
    if backend is not None and backend not in ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {backend!r} not available; available: {list(ctx.allowed_backends)}",
        )


@router.get("/backends", summary="Available AI backends for the dropdown")
async def backends() -> dict[str, Any]:
    ctx = _get_ctx()
    return {
        "backends": list(ctx.allowed_backends),
        "default": ctx.default_backend,
        "available": ctx.analyzer is not None,
    }


@router.post("/outlook/analyze", summary="Which sectors gain importance, and which fade")
async def analyze_outlook(body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)

    try:
        context = await ctx.builder.build_board()
    except EquitySectorContextError as exc:
        # The measured view not being rendered yet is a 503, not a 500: the
        # daily cycle simply has not run, and that resolves itself.
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        return await analyzer.analyze_board(context, backend=req.backend, language=req.language)
    except Exception as exc:  # noqa: BLE001 — surface backend failures as 502
        logger.exception("equity_sector_outlook_failed")
        raise HTTPException(status_code=502, detail=f"analysis failed: {exc}") from exc


@router.post("/{sector_key}/analyze", summary="Which companies inside one sector carry potential")
async def analyze_sector_companies(sector_key: str, body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)

    key = sector_key.strip().lower()
    try:
        context = await ctx.builder.build_companies(key)
    except EquitySectorContextError as exc:
        message = str(exc)
        raise HTTPException(status_code=404 if "no such sector" in message else 503, detail=message) from exc

    if not context.companies:
        raise HTTPException(
            status_code=422,
            detail=(
                f"no scored companies in {key!r} yet — the sector exists but none of its members "
                "have enough adjusted history above the liquidity floor"
            ),
        )

    try:
        return await analyzer.analyze_companies(context, backend=req.backend, language=req.language)
    except Exception as exc:  # noqa: BLE001 — surface backend failures as 502
        logger.exception("equity_sector_companies_failed", sector=key)
        raise HTTPException(status_code=502, detail=f"analysis failed: {exc}") from exc
