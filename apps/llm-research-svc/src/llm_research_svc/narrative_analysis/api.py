"""HTTP API for on-demand narrative opportunity analysis.

Mounted on the llm-research-svc app and proxied by the api-gateway under
``/api/v1/narrative-analysis/*``. Follows the service's module-singleton wiring
(``init_narrative_analysis_api`` is called once from the lifespan).

Synchronous by design: one request → one structured LLM call → one validated
verdict. There is no queue and no persistence — a re-click regenerates. The
gateway route carries a timeout that covers the slowest backend budget.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language
from llm_research_svc.narrative_analysis.analyzer import NarrativeAnalyzer
from llm_research_svc.narrative_analysis.snapshot import SnapshotReader, find_narrative, find_portfolio, find_token
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/narrative-analysis", tags=["narrative-analysis"])

#: Cap the number of tokens fed to the bulk read (prompt size + latency bound).
_MARKET_MAX_TOKENS = 20


@dataclass
class NarrativeAnalysisContext:
    """Runtime dependencies for the narrative-analysis endpoints."""

    reader: SnapshotReader
    analyzer: NarrativeAnalyzer | None
    default_backend: str
    #: The backend a request with no override would ACTUALLY use. The
    #: field above is the configured one, which the runtime control can
    #: have moved off — and a dropdown that names the wrong default is
    #: worse than none, because it looks like an answer.
    current_backend: Callable[[], Awaitable[str]] | None = None
    #: Models each backend will accept, so the dashboard can offer the
    #: choice instead of silently using whatever the runtime default is.
    models: dict[str, list[str]] = field(default_factory=dict)
    #: Backends an analyze request may target (empty = no LLM available).
    allowed_backends: tuple[str, ...] = ()


_ctx: NarrativeAnalysisContext | None = None


def init_narrative_analysis_api(ctx: NarrativeAnalysisContext) -> None:
    """Install the runtime context. Called once during service startup."""
    global _ctx  # noqa: PLW0603 — module singleton, mirrors news api wiring
    _ctx = ctx


def _get_ctx() -> NarrativeAnalysisContext:
    if _ctx is None:
        raise HTTPException(status_code=503, detail="narrative analysis not initialized")
    return _ctx


def _require_analyzer(ctx: NarrativeAnalysisContext) -> NarrativeAnalyzer:
    if ctx.analyzer is None:
        raise HTTPException(status_code=503, detail="AI analysis backend unavailable")
    return ctx.analyzer


def _validate_backend(ctx: NarrativeAnalysisContext, backend: str | None) -> None:
    if backend is not None and backend not in ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {backend!r} not available; available: {list(ctx.allowed_backends)}",
        )


class AnalyzeRequest(BaseModel):
    """Operator-initiated analysis request."""

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-analysis AI source override (dashboard dropdown); None = runtime default.
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend. None = the backend's own default.
    model: str | None = Field(default=None, max_length=64)
    #: Output language for the prose fields (i18n P2); follows the UI locale.
    language: Language = DEFAULT_LANGUAGE


@router.get("/backends", summary="Available AI backends for the dropdown")
async def backends() -> dict[str, Any]:
    ctx = _get_ctx()
    return {
        "backends": list(ctx.allowed_backends),
        "default": (await ctx.current_backend()) if ctx.current_backend is not None else ctx.default_backend,
        "models": ctx.models,
        "available": ctx.analyzer is not None,
    }


@router.post("/opportunities/analyze", summary="Analyze the current opportunity set ('most logical now')")
async def analyze_market(body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)

    opp = await ctx.reader.opportunities()
    if opp is None:
        raise HTTPException(status_code=404, detail="no opportunities snapshot available yet")
    tokens = list(opp.payload.get("tokens", []))[:_MARKET_MAX_TOKENS]
    if not tokens:
        raise HTTPException(status_code=404, detail="opportunities snapshot is empty")
    flows = await ctx.reader.capital_flows()

    analysis, meta = await analyzer.analyze_market(
        tokens,
        flows.payload if flows is not None else None,
        requested_backend=req.backend,
        model_name=req.model,
        language=req.language,
    )
    logger.info("narrative_market_analysis_served", requested_by=req.requested_by, backend=meta["backend"])
    return {
        "kind": "market",
        "analysis": analysis.model_dump(mode="json"),
        "token_count": len(tokens),
        "snapshot_generated_at": opp.generated_at.isoformat(),
        **meta,
    }


@router.post("/opportunities/{token_id}/analyze", summary="Analyze one token (AI due-diligence)")
async def analyze_token(token_id: str, body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)

    opp = await ctx.reader.opportunities()
    if opp is None:
        raise HTTPException(status_code=404, detail="no opportunities snapshot available yet")
    token = find_token(opp.payload, token_id)
    if token is None:
        raise HTTPException(status_code=404, detail=f"token {token_id!r} not in the current opportunity set")

    analysis, meta = await analyzer.analyze_token(
        token, requested_backend=req.backend, model_name=req.model, language=req.language
    )
    logger.info(
        "narrative_token_analysis_served",
        token=token.get("symbol") or token.get("id"),
        requested_by=req.requested_by,
        backend=meta["backend"],
    )
    return {
        "kind": "token",
        "token_id": token.get("id"),
        "symbol": token.get("symbol"),
        "analysis": analysis.model_dump(mode="json"),
        "snapshot_generated_at": opp.generated_at.isoformat(),
        **meta,
    }


@router.post("/capital-flows/analyze", summary="Analyze the current capital-flow picture (rotation + regime)")
async def analyze_flows(body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)

    flows = await ctx.reader.capital_flows()
    if flows is None:
        raise HTTPException(status_code=404, detail="no capital-flows snapshot available yet")

    analysis, meta = await analyzer.analyze_flows(
        flows.payload, requested_backend=req.backend, model_name=req.model, language=req.language
    )
    logger.info("narrative_flows_analysis_served", requested_by=req.requested_by, backend=meta["backend"])
    return {
        "kind": "flows",
        "analysis": analysis.model_dump(mode="json"),
        "snapshot_generated_at": flows.generated_at.isoformat(),
        **meta,
    }


@router.post("/radar/analyze", summary="Analyze the narrative radar ('where is capital rotating')")
async def analyze_radar(body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)

    radar = await ctx.reader.radar()
    if radar is None:
        raise HTTPException(status_code=404, detail="no radar snapshot available yet")
    narratives = list(radar.payload.get("narratives", []))[:_MARKET_MAX_TOKENS]
    if not narratives:
        raise HTTPException(status_code=404, detail="radar snapshot is empty")

    analysis, meta = await analyzer.analyze_radar(
        narratives, requested_backend=req.backend, model_name=req.model, language=req.language
    )
    logger.info("narrative_radar_analysis_served", requested_by=req.requested_by, backend=meta["backend"])
    return {
        "kind": "radar",
        "analysis": analysis.model_dump(mode="json"),
        "narrative_count": len(narratives),
        "snapshot_generated_at": radar.generated_at.isoformat(),
        **meta,
    }


@router.post("/radar/{narrative_id}/analyze", summary="Analyze one narrative")
async def analyze_narrative(narrative_id: str, body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)

    radar = await ctx.reader.radar()
    if radar is None:
        raise HTTPException(status_code=404, detail="no radar snapshot available yet")
    narrative = find_narrative(radar.payload, narrative_id)
    if narrative is None:
        raise HTTPException(status_code=404, detail=f"narrative {narrative_id!r} not in the current radar")

    analysis, meta = await analyzer.analyze_narrative(
        narrative, requested_backend=req.backend, model_name=req.model, language=req.language
    )
    logger.info(
        "narrative_analysis_served",
        narrative=narrative.get("name") or narrative.get("id"),
        requested_by=req.requested_by,
        backend=meta["backend"],
    )
    return {
        "kind": "narrative",
        "narrative_id": narrative.get("id"),
        "name": narrative.get("name"),
        "analysis": analysis.model_dump(mode="json"),
        "snapshot_generated_at": radar.generated_at.isoformat(),
        **meta,
    }


@router.post("/portfolios/analyze", summary="Compare the suggested portfolios ('which fits the regime now')")
async def analyze_portfolios(body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)

    snap = await ctx.reader.portfolios()
    if snap is None:
        raise HTTPException(status_code=404, detail="no portfolios snapshot available yet")
    portfolios = dict(snap.payload.get("portfolios", {}))
    if not portfolios:
        raise HTTPException(status_code=404, detail="portfolios snapshot is empty")

    analysis, meta = await analyzer.analyze_portfolios(
        portfolios, requested_backend=req.backend, model_name=req.model, language=req.language
    )
    logger.info("narrative_portfolios_analysis_served", requested_by=req.requested_by, backend=meta["backend"])
    return {
        "kind": "portfolios",
        "analysis": analysis.model_dump(mode="json"),
        "portfolio_count": len(portfolios),
        "snapshot_generated_at": snap.generated_at.isoformat(),
        **meta,
    }


@router.post("/portfolios/{template}/analyze", summary="Analyze one suggested portfolio's construction")
async def analyze_portfolio(template: str, body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)

    snap = await ctx.reader.portfolios()
    if snap is None:
        raise HTTPException(status_code=404, detail="no portfolios snapshot available yet")
    found = find_portfolio(snap.payload, template)
    if found is None:
        raise HTTPException(status_code=404, detail=f"portfolio {template!r} not in the current set")
    name, book = found

    analysis, meta = await analyzer.analyze_portfolio(
        name, book, requested_backend=req.backend, model_name=req.model, language=req.language
    )
    logger.info(
        "narrative_portfolio_analysis_served", template=name, requested_by=req.requested_by, backend=meta["backend"]
    )
    return {
        "kind": "portfolio",
        "template": name,
        "analysis": analysis.model_dump(mode="json"),
        "snapshot_generated_at": snap.generated_at.isoformat(),
        **meta,
    }
