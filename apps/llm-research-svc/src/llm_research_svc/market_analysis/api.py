"""HTTP API for on-demand per-pair chart analysis.

Mounted on the llm-research-svc app and proxied by the api-gateway under
``/api/v1/market-analysis/*``. Follows the service's module-singleton wiring
(``init_market_analysis_api`` is called once from the lifespan).

Synchronous by design: one request → context gather → one structured LLM
call → one validated read. No queue, no persistence — a re-click regenerates.
The gateway route carries a timeout that covers the slowest backend budget.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, HTTPException
from platform_llm.language import DEFAULT_LANGUAGE, Language
from pydantic import BaseModel, Field

from llm_research_svc.market_analysis.analyzer import MarketPairAnalyzer
from llm_research_svc.market_analysis.context import PairContextBuilder, PairContextError
from llm_research_svc.task_llm import WindowSource, backends_view
from platform_config import get_clock
from platform_models import SymbolFormatError, normalize_symbol
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/market-analysis", tags=["market-analysis"])

#: Chart intervals whose computed levels the analysis may anchor to.
_ALLOWED_INTERVALS = ("1m", "5m", "15m", "1h", "4h", "1d")


@dataclass
class MarketAnalysisContext:
    """Runtime dependencies for the market-analysis endpoints."""

    builder: PairContextBuilder
    analyzer: MarketPairAnalyzer | None
    default_backend: str
    #: Backends an analyze request may target (empty = no LLM available).
    allowed_backends: tuple[str, ...] = ()
    #: The job's starting choices for the window (its pick, or the general
    #: one). None when no LLM backend is wired.
    window: WindowSource | None = None


_ctx: MarketAnalysisContext | None = None


def init_market_analysis_api(ctx: MarketAnalysisContext) -> None:
    """Install the runtime context. Called once during service startup."""
    global _ctx  # noqa: PLW0603 — module singleton, mirrors narrative api wiring
    _ctx = ctx


def _get_ctx() -> MarketAnalysisContext:
    if _ctx is None:
        raise HTTPException(status_code=503, detail="market analysis not initialized")
    return _ctx


def _require_analyzer(ctx: MarketAnalysisContext) -> MarketPairAnalyzer:
    if ctx.analyzer is None:
        raise HTTPException(status_code=503, detail="AI analysis backend unavailable")
    return ctx.analyzer


def _validate_backend(ctx: MarketAnalysisContext, backend: str | None) -> None:
    if backend is not None and backend not in ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {backend!r} not available; available: {list(ctx.allowed_backends)}",
        )


def _normalize_symbol(symbol: str, *, exchange: str) -> str:
    """Venue-aware symbol gate: BTC-USDT on crypto venues, AAPL on equity ones."""
    try:
        return normalize_symbol(symbol, exchange=exchange)
    except SymbolFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class AnalyzeRequest(BaseModel):
    """Operator-initiated analysis request."""

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-analysis AI source override (dashboard dropdown); None = runtime default.
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the job's pick or the backend's default.
    model: str | None = Field(default=None, max_length=64)
    exchange: str = Field(default="binance", min_length=1, max_length=32)
    #: Chart interval whose computed levels anchor the read (chart parity).
    interval: str = Field(default="1h", max_length=8)
    #: Output language for the prose fields (i18n P2); follows the UI locale.
    language: Language = DEFAULT_LANGUAGE


class FuseRequest(BaseModel):
    """Operator-initiated fusion of the cached component reads (LLM fusion mode).

    The components are the client's cached analysis payloads — the server does
    NOT re-run them; a missing component is simply missing evidence.
    """

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the job's pick or the backend's default.
    model: str | None = Field(default=None, max_length=64)
    #: Venue of the fused symbol — decides the accepted symbol shape (equities
    #: are plain tickers). Fusion itself reads only the cached components.
    exchange: str = Field(default="binance", min_length=1, max_length=32)
    technical: dict[str, Any] | None = None
    news: dict[str, Any] | None = None
    bias: dict[str, Any] | None = None
    last_close: float | None = Field(default=None, gt=0.0)
    #: Output language for the prose fields (i18n P2); follows the UI locale.
    language: Language = DEFAULT_LANGUAGE


@router.get("/backends", summary="Available AI backends for the dropdown")
async def backends() -> dict[str, Any]:
    ctx = _get_ctx()
    return await backends_view(
        ctx.window, allowed=ctx.allowed_backends, default=ctx.default_backend, available=ctx.analyzer is not None
    )


@router.post("/{symbol}/analyze", summary="Analyze one pair's chart context (direction, levels, zones)")
async def analyze_pair(symbol: str, body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)
    if req.interval not in _ALLOWED_INTERVALS:
        raise HTTPException(
            status_code=422, detail=f"unsupported interval {req.interval!r}; supported: {_ALLOWED_INTERVALS}"
        )
    exchange = req.exchange.strip().lower()
    pair = _normalize_symbol(symbol, exchange=exchange)

    try:
        context = await ctx.builder.build(symbol=pair, exchange=exchange, interval=req.interval)
    except PairContextError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        analysis, meta = await analyzer.analyze_pair(
            context, requested_backend=req.backend, model_name=req.model, language=req.language
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — LLM backends fail in arbitrary ways (malformed JSON, timeouts)
        logger.error("market_pair_analysis_failed", symbol=pair, error=str(exc), error_type=type(exc).__name__)
        raise HTTPException(
            status_code=502,
            detail=f"AI backend returned an unusable result ({type(exc).__name__}) — re-run the analysis",
        ) from exc
    logger.info(
        "market_pair_analysis_served",
        symbol=pair,
        exchange=exchange,
        requested_by=req.requested_by,
        backend=meta["backend"],
        news_count=len(context.articles),
        levels_included=context.levels is not None,
    )
    return {
        "kind": "pair",
        "symbol": pair,
        "exchange": exchange,
        "interval": req.interval,
        "last_close": context.last_close,
        "levels_included": context.levels is not None,
        "news_count": len(context.articles),
        "analysis": analysis.model_dump(mode="json"),
        "snapshot_generated_at": context.generated_at.isoformat(),
        **meta,
    }


@router.post("/{symbol}/fuse", summary="Fuse cached component reads into one directional outlook (LLM fusion mode)")
async def fuse_outlook(symbol: str, body: FuseRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or FuseRequest()
    _validate_backend(ctx, req.backend)
    pair = _normalize_symbol(symbol, exchange=req.exchange.strip().lower())
    components = [name for name, c in (("technical", req.technical), ("news", req.news), ("bias", req.bias)) if c]
    if not components:
        raise HTTPException(
            status_code=422, detail="at least one component (technical, news, bias) is required to fuse"
        )

    now = get_clock().now()
    try:
        outlook, meta = await analyzer.fuse_outlook(
            symbol=pair,
            technical=req.technical,
            news=req.news,
            bias=req.bias,
            last_close=req.last_close,
            requested_backend=req.backend,
            model_name=req.model,
            language=req.language,
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — LLM backends fail in arbitrary ways (malformed JSON, timeouts)
        logger.error("outlook_fuse_failed", symbol=pair, error=str(exc), error_type=type(exc).__name__)
        raise HTTPException(
            status_code=502,
            detail=f"AI backend returned an unusable result ({type(exc).__name__}) — re-run the analysis",
        ) from exc

    logger.info(
        "outlook_fuse_served",
        symbol=pair,
        requested_by=req.requested_by,
        backend=meta["backend"],
        components=components,
    )
    return {
        "kind": "outlook_fuse",
        "symbol": pair,
        "components": components,
        "analysis": outlook.model_dump(mode="json"),
        "snapshot_generated_at": now.isoformat(),
        **meta,
    }
