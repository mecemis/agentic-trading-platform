"""HTTP API for on-demand squeeze-radar analysis.

Mounted on llm-research-svc and proxied by the api-gateway under
``/api/v1/squeeze-analysis/*``. Follows the service's module-singleton wiring
(``init_squeeze_analysis_api`` is called once from the lifespan).

Synchronous by design: one request → context gather → one structured LLM call →
one validated read. No queue, no persistence — a re-click regenerates.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, HTTPException
from platform_llm.language import DEFAULT_LANGUAGE, Language
from pydantic import BaseModel, Field

from llm_research_svc.squeeze_analysis.analyzer import SqueezeAnalyzer
from llm_research_svc.squeeze_analysis.context import (
    MAX_BATCH_SYMBOLS,
    SqueezeContextBuilder,
    SqueezeContextError,
)
from llm_research_svc.task_llm import WindowSource, backends_view
from platform_models import SymbolFormatError, normalize_symbol
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/squeeze-analysis", tags=["squeeze-analysis"])

_ALLOWED_DIRECTIONS = ("short", "long")


@dataclass
class SqueezeAnalysisContext:
    """Runtime dependencies for the squeeze-analysis endpoints."""

    builder: SqueezeContextBuilder
    analyzer: SqueezeAnalyzer | None
    default_backend: str
    #: Backends an analyze request may target (empty = no LLM available).
    allowed_backends: tuple[str, ...] = ()
    #: The job's starting choices for the window (its pick, or the general
    #: one). None when no LLM backend is wired.
    window: WindowSource | None = None


_ctx: SqueezeAnalysisContext | None = None


def init_squeeze_analysis_api(ctx: SqueezeAnalysisContext) -> None:
    """Install the runtime context. Called once during service startup."""
    global _ctx  # noqa: PLW0603 — module singleton, mirrors market-analysis wiring
    _ctx = ctx


def _get_ctx() -> SqueezeAnalysisContext:
    if _ctx is None:
        raise HTTPException(status_code=503, detail="squeeze analysis not initialized")
    return _ctx


class SqueezeAnalyzeRequest(BaseModel):
    """Operator-initiated analysis request.

    Every field here must be mirrored by the api-gateway proxy model — fields
    missing there are silently dropped, which has bitten this platform before
    (an analysis would quietly ignore the requested language or backend).
    """

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-analysis AI source override (dashboard dropdown); None = runtime default.
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the job's pick or the backend's default.
    model: str | None = Field(default=None, max_length=64)
    exchange: str = Field(default="binance", min_length=1, max_length=32)
    #: Which side is being assessed: shorts squeezed, or longs flushed.
    direction: str = Field(default="short", max_length=8)
    #: Output language for the prose fields; follows the UI locale.
    language: Language = DEFAULT_LANGUAGE


class SqueezeBatchRequest(BaseModel):
    """Compare several symbols from the same scan in one call.

    Mirrored field-for-field by the api-gateway proxy model.
    """

    symbols: list[str] = Field(min_length=1, max_length=MAX_BATCH_SYMBOLS)
    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the job's pick or the backend's default.
    model: str | None = Field(default=None, max_length=64)
    exchange: str = Field(default="binance", min_length=1, max_length=32)
    direction: str = Field(default="short", max_length=8)
    language: Language = DEFAULT_LANGUAGE


@router.get("/backends", summary="Available AI backends for the dropdown")
async def backends() -> dict[str, Any]:
    ctx = _get_ctx()
    return await backends_view(
        ctx.window, allowed=ctx.allowed_backends, default=ctx.default_backend, available=ctx.analyzer is not None
    )


@router.post("/{symbol}/analyze", summary="Interpret one symbol's forced-closure pressure")
async def analyze_squeeze(symbol: str, body: SqueezeAnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    if ctx.analyzer is None:
        raise HTTPException(status_code=503, detail="AI analysis backend unavailable")
    req = body or SqueezeAnalyzeRequest()
    if req.backend is not None and req.backend not in ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {req.backend!r} not available; available: {list(ctx.allowed_backends)}",
        )
    if req.direction not in _ALLOWED_DIRECTIONS:
        raise HTTPException(status_code=422, detail=f"direction must be one of {_ALLOWED_DIRECTIONS}")

    exchange = req.exchange.strip().lower()
    try:
        normalized = normalize_symbol(symbol, exchange=exchange)
    except SymbolFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        context = await ctx.builder.build(symbol=normalized, exchange=exchange, direction=req.direction)
    except SqueezeContextError as exc:
        # No scoreable read is a 404 (the symbol has no history), not a 500 —
        # it is the normal state for a freshly listed perp.
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        return await ctx.analyzer.analyze(context, backend=req.backend, model=req.model, language=req.language)
    except Exception as exc:  # noqa: BLE001 — surface backend failures as 502
        logger.exception("squeeze_analysis_failed", symbol=normalized, direction=req.direction)
        raise HTTPException(status_code=502, detail=f"analysis failed: {exc}") from exc


@router.post("/batch", summary="Compare several symbols' forced-closure evidence in one read")
async def analyze_batch(body: SqueezeBatchRequest) -> dict[str, Any]:
    ctx = _get_ctx()
    if ctx.analyzer is None:
        raise HTTPException(status_code=503, detail="AI analysis backend unavailable")
    if body.backend is not None and body.backend not in ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {body.backend!r} not available; available: {list(ctx.allowed_backends)}",
        )
    if body.direction not in _ALLOWED_DIRECTIONS:
        raise HTTPException(status_code=422, detail=f"direction must be one of {_ALLOWED_DIRECTIONS}")

    exchange = body.exchange.strip().lower()
    normalized: list[str] = []
    for symbol in body.symbols:
        try:
            normalized.append(normalize_symbol(symbol, exchange=exchange))
        except SymbolFormatError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    contexts = await ctx.builder.build_batch(symbols=normalized, exchange=exchange, direction=body.direction)
    if not contexts:
        # Every requested symbol lacked a scoreable read. That is a 404 about
        # the selection, not a server error.
        raise HTTPException(status_code=404, detail="none of the requested symbols have a scoreable read")

    try:
        result = await ctx.analyzer.analyze_batch(
            contexts, direction=body.direction, backend=body.backend, model=body.model, language=body.language
        )
    except Exception as exc:  # noqa: BLE001 — surface backend failures as 502
        logger.exception("squeeze_batch_analysis_failed", symbols=len(contexts))
        raise HTTPException(status_code=502, detail=f"analysis failed: {exc}") from exc

    # Tell the caller which symbols were dropped for lack of history rather than
    # silently returning a shorter ranking than they asked for.
    result["requested"] = normalized
    result["skipped"] = [s for s in normalized if s not in {c.symbol for c in contexts}]
    return result
