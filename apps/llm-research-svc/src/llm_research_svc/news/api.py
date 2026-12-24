"""HTTP API for the news feature (read + queue-analysis, no side effects on
anything but the ``news`` schema).

Mounted on the llm-research-svc app and proxied by the api-gateway under
``/api/v1/news/*``. Follows the service's module-singleton wiring pattern
(``init_news_api`` is called from the lifespan once the store exists).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from platform_llm.language import DEFAULT_LANGUAGE, Language, localized_prompt_version
from pydantic import BaseModel, Field

from llm_research_svc.news.models import FeedbackVerdict
from llm_research_svc.news.store import PostgresNewsStore
from llm_research_svc.news.synthesis import NewsSynthesizer
from llm_research_svc.task_llm import WindowSource, backends_view
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/news", tags=["news"])

_DEFAULT_LIMIT = 50


@dataclass
class NewsApiContext:
    """Runtime dependencies for the news endpoints."""

    store: PostgresNewsStore
    analysis_available: bool
    max_limit: int = 100
    #: Backends an analyze request may target (empty = no override allowed).
    allowed_backends: tuple[str, ...] = ()
    #: Synchronous multi-article synthesizer; None = synthesis endpoints 503.
    synthesizer: NewsSynthesizer | None = None
    default_backend: str = ""
    #: Base prompt version of the per-article analysis worker. Queued rows
    #: store its language-suffixed form so the async worker knows the
    #: requested output language (the queue's only language carrier).
    analysis_prompt_version: str = ""
    #: Starting choices of the article-analysis and news-summary windows.
    analysis_window: WindowSource | None = None
    synthesis_window: WindowSource | None = None


_ctx: NewsApiContext | None = None


def init_news_api(ctx: NewsApiContext) -> None:
    """Install the runtime context. Called once during service startup."""
    global _ctx  # noqa: PLW0603 — module singleton, mirrors main.py's control wiring
    _ctx = ctx


def _get_ctx() -> NewsApiContext:
    if _ctx is None:
        raise HTTPException(status_code=503, detail="news feature not initialized")
    return _ctx


def _asset_from_symbol(symbol: str) -> str:
    """'BTC-USDT' → 'BTC'; a bare asset ('BTC') passes through."""
    return symbol.split("-", 1)[0].strip().upper()


def _require_uuid(value: str, *, what: str) -> str:
    """Reject malformed ids up front (asyncpg would 500 on a bad uuid literal)."""
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=f"{what} not found") from exc


class AnalyzeRequest(BaseModel):
    """Operator-initiated analysis request."""

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-analysis AI source override (dashboard dropdown); None = runtime control.
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the job's pick or the backend's default.
    model: str | None = Field(default=None, max_length=64)
    #: Output language for the prose fields (i18n P2); follows the UI locale.
    language: Language = DEFAULT_LANGUAGE


class FeedbackRequest(BaseModel):
    """Operator verdict on a mapping edge or an analysis' direction."""

    verdict: FeedbackVerdict
    note: str = Field(default="", max_length=2000)
    submitted_by: str = Field(default="operator", min_length=1, max_length=64)


class SynthesizeRequest(BaseModel):
    """Operator-initiated multi-article synthesis request."""

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-analysis AI source override (dashboard dropdown); None = runtime control.
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend; None = the job's pick or the backend's default.
    model: str | None = Field(default=None, max_length=64)
    window_hours: int = Field(default=48, ge=1, le=168, description="Only articles published within this window")
    max_articles: int = Field(default=15, ge=3, le=25, description="Cap on articles fed to the synthesis")
    #: Output language for the prose fields (i18n P2); follows the UI locale.
    language: Language = DEFAULT_LANGUAGE


@router.get("/backends", summary="Available AI backends for a news window")
async def backends(job: Literal["analysis", "synthesis"] = Query(default="analysis")) -> dict[str, Any]:
    """``job=analysis`` is the article window, ``job=synthesis`` the news summary."""
    ctx = _get_ctx()
    if job == "analysis":
        window, available = ctx.analysis_window, ctx.analysis_available
    else:
        window, available = ctx.synthesis_window, ctx.synthesizer is not None
    return await backends_view(window, allowed=ctx.allowed_backends, default=ctx.default_backend, available=available)


@router.post("/synthesis/{symbol}", summary="Synthesize the recent news flow for one asset (combined lean)")
async def synthesize_news(symbol: str, body: SynthesizeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    if ctx.synthesizer is None:
        raise HTTPException(status_code=503, detail="AI analysis backend unavailable")
    req = body or SynthesizeRequest()
    if req.backend is not None and req.backend not in ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {req.backend!r} not available; available: {list(ctx.allowed_backends)}",
        )
    asset = _asset_from_symbol(symbol)
    if not asset:
        raise HTTPException(status_code=422, detail=f"invalid symbol {symbol!r}")

    now = get_clock().now()
    since = now - timedelta(hours=req.window_hours)
    articles = await ctx.store.list_articles(asset=asset, include_broad=True, limit=req.max_articles, before=None)
    in_window = [a for a in articles if isinstance(a.get("published_at"), datetime) and a["published_at"] >= since]
    if not in_window:
        raise HTTPException(
            status_code=404, detail=f"no articles mapped to {asset} published in the last {req.window_hours}h"
        )
    completed = await ctx.store.list_completed_analyses(asset=asset, limit=req.max_articles, since=since)

    try:
        synthesis, meta = await ctx.synthesizer.synthesize(
            asset=asset,
            articles=in_window,
            completed=completed,
            window_hours=req.window_hours,
            now=now,
            requested_backend=req.backend,
            model_name=req.model,
            language=req.language,
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — LLM backends fail in arbitrary ways (malformed JSON, timeouts)
        logger.error("news_synthesis_failed", asset=asset, error=str(exc), error_type=type(exc).__name__)
        raise HTTPException(
            status_code=502,
            detail=f"AI backend returned an unusable result ({type(exc).__name__}) — re-run the analysis",
        ) from exc

    logger.info(
        "news_synthesis_served",
        asset=asset,
        requested_by=req.requested_by,
        backend=meta["backend"],
        articles=len(in_window),
        prior_reads=len(completed),
    )
    return {
        "kind": "news_synthesis",
        "symbol": symbol,
        "asset": asset,
        "window_hours": req.window_hours,
        "article_count": len(in_window),
        "analyzed_count": len(completed),
        "analysis": synthesis.model_dump(mode="json"),
        "snapshot_generated_at": now.isoformat(),
        **meta,
    }


@router.get("/articles")
async def list_articles(
    symbol: str | None = Query(default=None, description="Platform pair (BTC-USDT) or base asset (BTC)"),
    include_broad: bool = Query(default=True, description="Include broad-market articles"),
    limit: int = Query(default=_DEFAULT_LIMIT, ge=1),
    before: datetime | None = Query(default=None, description="Paginate: articles published before this UTC time"),
) -> dict[str, Any]:
    """Newest-first articles, optionally filtered to one asset/pair."""
    ctx = _get_ctx()
    capped = min(limit, ctx.max_limit)
    articles = await ctx.store.list_articles(
        asset=_asset_from_symbol(symbol) if symbol else None,
        include_broad=include_broad,
        limit=capped,
        before=before,
    )
    return {"articles": articles, "count": len(articles), "symbol": symbol, "include_broad": include_broad}


@router.get("/articles/{article_id}")
async def get_article(article_id: str) -> dict[str, Any]:
    """Full article detail: body, extraction status, mappings, analyses."""
    ctx = _get_ctx()
    article = await ctx.store.get_article(_require_uuid(article_id, what="article"))
    if article is None:
        raise HTTPException(status_code=404, detail="article not found")
    return article


@router.post("/articles/{article_id}/analyze", status_code=202)
async def request_analysis(article_id: str, body: AnalyzeRequest | None = None) -> dict[str, Any]:
    """Queue a manual AI analysis. Idempotent: an active request is returned as-is."""
    ctx = _get_ctx()
    if not ctx.analysis_available:
        raise HTTPException(status_code=503, detail="AI analysis backend unavailable")
    requested_by = body.requested_by if body is not None else "operator"
    backend = body.backend if body is not None else None
    model = body.model if body is not None else None
    language = body.language if body is not None else DEFAULT_LANGUAGE
    if backend is not None and backend not in ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {backend!r} not available; available: {list(ctx.allowed_backends)}",
        )
    analysis = await ctx.store.queue_analysis(
        _require_uuid(article_id, what="article"),
        requested_by=requested_by,
        backend=backend,
        model=model,
        prompt_version=localized_prompt_version(ctx.analysis_prompt_version, language),
    )
    if analysis is None:
        raise HTTPException(status_code=404, detail="article not found")
    logger.info("news_analysis_requested", article_id=article_id, requested_by=requested_by, backend=backend)
    return analysis


@router.get("/analyses/{analysis_id}")
async def get_analysis(analysis_id: str) -> dict[str, Any]:
    """Poll one analysis: queued/running/completed/failed/cancelled + validated result."""
    ctx = _get_ctx()
    analysis = await ctx.store.get_analysis(_require_uuid(analysis_id, what="analysis"))
    if analysis is None:
        raise HTTPException(status_code=404, detail="analysis not found")
    return analysis


@router.post("/analyses/{analysis_id}/cancel")
async def cancel_analysis(analysis_id: str) -> dict[str, Any]:
    """Operator cancel for a queued/running analysis (terminal ``cancelled``).

    The in-flight LLM call (if any) is not interrupted, but its result is
    discarded — completion writes are guarded on ``status='running'``.
    """
    ctx = _get_ctx()
    checked_id = _require_uuid(analysis_id, what="analysis")
    cancelled = await ctx.store.cancel_analysis(checked_id)
    if cancelled is not None:
        logger.info("news_analysis_cancelled", analysis_id=analysis_id)
        return cancelled
    existing = await ctx.store.get_analysis(checked_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="analysis not found")
    raise HTTPException(status_code=409, detail=f"analysis is already {existing['status']}")


@router.post("/articles/{article_id}/assets/{asset}/feedback")
async def submit_mapping_feedback(article_id: str, asset: str, body: FeedbackRequest) -> dict[str, Any]:
    """Operator verdict on one article→asset mapping edge (latest wins)."""
    ctx = _get_ctx()
    row = await ctx.store.submit_mapping_feedback(
        _require_uuid(article_id, what="article"),
        asset=asset,
        verdict=body.verdict,
        note=body.note,
        submitted_by=body.submitted_by,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="mapping edge not found")
    logger.info(
        "news_mapping_feedback",
        article_id=article_id,
        asset=asset.upper(),
        verdict=body.verdict.value,
        submitted_by=body.submitted_by,
    )
    return row


@router.post("/analyses/{analysis_id}/feedback")
async def submit_analysis_feedback(analysis_id: str, body: FeedbackRequest) -> dict[str, Any]:
    """Operator verdict on a completed analysis' direction (latest wins)."""
    ctx = _get_ctx()
    row = await ctx.store.submit_analysis_feedback(
        _require_uuid(analysis_id, what="analysis"),
        verdict=body.verdict,
        note=body.note,
        submitted_by=body.submitted_by,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="completed analysis not found")
    logger.info(
        "news_analysis_feedback",
        analysis_id=analysis_id,
        verdict=body.verdict.value,
        submitted_by=body.submitted_by,
    )
    return row


@router.get("/feedback")
async def list_feedback(limit: int = Query(default=100, ge=1)) -> dict[str, Any]:
    """Recent operator feedback (calibration/review export)."""
    ctx = _get_ctx()
    rows = await ctx.store.list_feedback(limit=min(limit, ctx.max_limit * 5))
    return {"feedback": rows, "count": len(rows)}


@router.get("/publishers")
async def publisher_stats() -> dict[str, Any]:
    """Per-publisher reliability signals (articles, extraction, feedback, calibration).

    Descriptive statistics, not an authority score — small samples dominate
    early on; interpret alongside the calibration volume caveat.
    """
    ctx = _get_ctx()
    publishers = await ctx.store.publisher_stats()
    return {"publishers": publishers, "count": len(publishers)}


@router.get("/calibration")
async def calibration_summary() -> dict[str, Any]:
    """AI-confidence calibration readout: stated confidence vs realized returns.

    Research measurement only. `hit_rate` vs `mean_confidence` is the headline:
    a calibrated model's confidence tracks its realized hit frequency.
    """
    ctx = _get_ctx()
    return await ctx.store.calibration_summary()


@router.get("/status")
async def news_status() -> dict[str, Any]:
    """Ops snapshot: article counts, extraction backlog, analysis queue."""
    ctx = _get_ctx()
    summary = await ctx.store.status_summary()
    summary["analysis_available"] = ctx.analysis_available
    return summary
