"""HTTP API for the TEFAS fund analyses.

Mounted on llm-research-svc, proxied by the api-gateway. Synchronous by design:
one request -> context gather -> one structured LLM call -> one validated read.
No queue, no persistence; a re-click regenerates, and the dashboard's shared
analysis shell caches the result client-side like every other analysis here.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from llm_research_svc.fund_analysis.analyzer import FundAnalyzer
from llm_research_svc.fund_analysis.context import FundContextBuilder, FundContextError
from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/fund-analysis", tags=["fund-analysis"])


@dataclass
class FundAnalysisContext:
    """Runtime dependencies for the endpoints."""

    builder: FundContextBuilder
    analyzer: FundAnalyzer | None
    default_backend: str
    #: The backend a request with no override would ACTUALLY use. The
    #: field above is the configured one, which the runtime control can
    #: have moved off — and a dropdown that names the wrong default is
    #: worse than none, because it looks like an answer.
    current_backend: Callable[[], Awaitable[str]] | None = None
    #: Models each backend will accept, so the dashboard can offer the
    #: choice instead of silently using whatever the runtime default is.
    models: dict[str, list[str]] = field(default_factory=dict)
    allowed_backends: tuple[str, ...] = ()


_ctx: FundAnalysisContext | None = None


def init_fund_analysis_api(ctx: FundAnalysisContext) -> None:
    """Install the runtime context. Called once during service startup."""
    global _ctx  # noqa: PLW0603 — module singleton, mirrors the sibling features
    _ctx = ctx


def _get_ctx() -> FundAnalysisContext:
    if _ctx is None:
        raise HTTPException(status_code=503, detail="fund analysis not initialized")
    return _ctx


class AnalyzeRequest(BaseModel):
    """Operator-initiated analysis request.

    Every field here must be mirrored by the api-gateway proxy model — fields
    missing there are silently dropped, which has bitten this platform before.
    """

    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    backend: str | None = Field(default=None, max_length=24)
    #: Model within that backend. None = the backend's own default.
    model: str | None = Field(default=None, max_length=64)
    language: Language = DEFAULT_LANGUAGE
    #: Trailing window the measured context is gathered over. Only the fund read
    #: uses it; the rotation is always the latest snapshot.
    window: str = Field(default="1y", max_length=8)


def _require_analyzer(ctx: FundAnalysisContext) -> FundAnalyzer:
    if ctx.analyzer is None:
        raise HTTPException(status_code=503, detail="AI analysis backend unavailable")
    return ctx.analyzer


def _validate_backend(ctx: FundAnalysisContext, backend: str | None) -> None:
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
        "default": (await ctx.current_backend()) if ctx.current_backend is not None else ctx.default_backend,
        "models": ctx.models,
        "available": ctx.analyzer is not None,
    }


@router.post("/rotation/analyze", summary="Where money is moving between fund categories")
async def analyze_rotation(body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)

    try:
        context = await ctx.builder.build_rotation()
    except FundContextError as exc:
        # The measured view not being built yet is a 503, not a 500: the TEFAS
        # cycle simply has not run, and that resolves itself.
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if not context.categories:
        raise HTTPException(
            status_code=422,
            detail="no fund categories measured yet — the universe is stored but analytics have not run",
        )

    try:
        return await analyzer.analyze_rotation(
            context, backend=req.backend, model_name=req.model, language=req.language
        )
    except Exception as exc:  # noqa: BLE001 — surface backend failures as 502
        logger.exception("fund_rotation_failed")
        raise HTTPException(status_code=502, detail=f"analysis failed: {exc}") from exc


class AllocationRequest(AnalyzeRequest):
    """Adds what the weights are being set for."""

    goal: str = Field(default="dengeli", min_length=1, max_length=48)
    horizon: str = Field(default="orta", max_length=32)
    #: Categories the builder can actually weight. Supplied by the caller so the
    #: model is never asked for a category that has no defined role.
    allowed: list[str] = Field(default_factory=list, max_length=8)


@router.post("/allocation/analyze", summary="Category weights for a goal — funds chosen elsewhere")
async def propose_allocation(body: AllocationRequest | None = None) -> dict[str, Any]:
    """The AI sets the ALLOCATION; the deterministic builder picks the funds.

    That division is the whole design. Choosing between asset classes is macro
    reasoning and is answerable; choosing between two funds in one category is a
    bet on manager skill, which was measured over five years and does not
    persist. The schema has no field for a fund code.
    """
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AllocationRequest()
    _validate_backend(ctx, req.backend)
    if not req.allowed:
        raise HTTPException(status_code=422, detail="no weightable categories supplied")

    try:
        context = await ctx.builder.build_rotation()
    except FundContextError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        return await analyzer.propose_allocation(
            context,
            goal=req.goal,
            horizon=req.horizon,
            allowed=req.allowed,
            backend=req.backend,
            model_name=req.model,
            language=req.language,
        )
    except Exception as exc:  # noqa: BLE001 — surface backend failures as 502
        logger.exception("fund_allocation_failed")
        raise HTTPException(status_code=502, detail=f"allocation failed: {exc}") from exc


class ForecastRequest(AnalyzeRequest):
    """Adds how wide the candidate board is."""

    #: Funds put in front of the model, largest first. Above roughly forty the
    #: board stops fitting in a prompt the model reasons over rather than skims.
    limit: int = Field(default=40, ge=5, le=60)


@router.post("/forecast/analyze", summary="Which funds are best placed from here — logged and scored later")
async def forecast_funds(body: ForecastRequest | None = None) -> dict[str, Any]:
    """A ranked forward view on individual funds.

    This is the one read here that makes a fund-level forward call, and it is
    offered on a narrow basis: the persistence research measured ONE predictor
    — ranking on trailing return — and killed it. Flows, exposure, regulatory
    events and the macro path were never tested, so refusing every forward call
    on the strength of that test would claim more than was measured.

    What keeps it honest is the log. Every call is stored the moment it is made,
    with the fund's price frozen against it, and settled against what actually
    happened when its horizon runs out. If the hit rate turns out to be no
    better than chance, the operator learns it from the scoreboard on this page
    rather than from losing money.
    """
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or ForecastRequest()
    _validate_backend(ctx, req.backend)

    try:
        context, candidates = await ctx.builder.build_forecast_board(limit=req.limit)
    except FundContextError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if not candidates:
        raise HTTPException(
            status_code=422,
            detail="no fund clears the size and measurement floors — there is nothing to forecast on yet",
        )

    try:
        result = await analyzer.forecast_funds(
            context, candidates, backend=req.backend, model_name=req.model, language=req.language
        )
    except Exception as exc:  # noqa: BLE001 — surface backend failures as 502
        logger.exception("fund_forecast_failed")
        raise HTTPException(status_code=502, detail=f"forecast failed: {exc}") from exc

    result["logged"] = await ctx.builder.log_forecast(
        result["analysis"],
        backend=str(result.get("backend") or ""),
        model=str(result.get("model") or ""),
        prompt_version=str(result.get("prompt_version") or ""),
    )
    result["candidates_offered"] = len(candidates)
    return result


@router.post("/{fon_kodu}/analyze", summary="What one fund has actually done for the money in it")
async def analyze_fund(fon_kodu: str, body: AnalyzeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    analyzer = _require_analyzer(ctx)
    req = body or AnalyzeRequest()
    _validate_backend(ctx, req.backend)

    code = fon_kodu.strip().upper()
    try:
        context = await ctx.builder.build_outlook(code, window=req.window)
    except FundContextError as exc:
        message = str(exc)
        raise HTTPException(status_code=404 if "no such fund" in message else 503, detail=message) from exc

    if context.fund.get("getiri_1y") is None and context.fund.get("trend") is None:
        # A fund the returns feed does not cover has a price series and nothing
        # else. There is no measured picture to reason against, and asking a
        # model to produce one anyway is how a page acquires invented analysis.
        raise HTTPException(
            status_code=422,
            detail=(
                f"{code} is not in the TEFAS-traded set, so no returns, trend or risk measures exist "
                "for it — there is nothing here for an analysis to reason against"
            ),
        )

    try:
        result = await analyzer.analyze_fund(context, backend=req.backend, model_name=req.model, language=req.language)
    except Exception as exc:  # noqa: BLE001 — surface backend failures as 502
        logger.exception("fund_outlook_failed", fon_kodu=code)
        raise HTTPException(status_code=502, detail=f"analysis failed: {exc}") from exc

    # The read states where this fund stands over three horizons, which is a
    # forward claim — so it goes into the same log the board forecast does, and
    # is settled against cash the same way. Without this the two AI surfaces
    # would hold themselves to different standards: one graded, one not.
    result["forecast_log"] = await ctx.builder.log_outlook(
        result["analysis"],
        fon_kodu=code,
        backend=str(result.get("backend") or ""),
        model=str(result.get("model") or ""),
        prompt_version=str(result.get("prompt_version") or ""),
    )
    return result
