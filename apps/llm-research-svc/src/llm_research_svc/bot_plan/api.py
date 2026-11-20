"""HTTP API for bot-plan proposals.

Mounted on llm-research-svc and proxied by the api-gateway under
``/api/v1/bot-plans/*``. Same module-singleton wiring and synchronous
posture as the market-analysis endpoints: one request → context gather →
one structured LLM call → one fail-closed validated plan. No persistence
here — a proposal only becomes durable when chart-bot-svc stores it at bot
creation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from llm_research_svc.bot_plan.models import BotTemplate
from llm_research_svc.bot_plan.planner import BotPlanner, PlanProposalError
from llm_research_svc.bot_plan.presets import (
    ENABLED_TEMPLATES,
    RISK_PRESETS,
    SELECTABLE_TEMPLATES,
    BotRiskProfile,
    get_preset,
)
from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language
from llm_research_svc.market_analysis.context import PairContextBuilder, PairContextError
from platform_models import SymbolFormatError, normalize_symbol
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/bot-plans", tags=["bot-plans"])

_ALLOWED_INTERVALS = ("1m", "5m", "15m", "1h", "4h", "1d")


@dataclass
class BotPlanContext:
    """Runtime dependencies for the bot-plan endpoints."""

    builder: PairContextBuilder
    planner: BotPlanner | None
    default_backend: str
    allowed_backends: tuple[str, ...] = ()


_ctx: BotPlanContext | None = None


def init_bot_plan_api(ctx: BotPlanContext) -> None:
    """Install the runtime context. Called once during service startup."""
    global _ctx  # noqa: PLW0603 — module singleton, mirrors market_analysis wiring
    _ctx = ctx


def _get_ctx() -> BotPlanContext:
    if _ctx is None:
        raise HTTPException(status_code=503, detail="bot plans not initialized")
    return _ctx


def _normalize_symbol(symbol: str, *, exchange: str) -> str:
    """Venue-aware symbol gate: BTC-USDT on crypto venues, AAPL on equity ones."""
    try:
        return normalize_symbol(symbol, exchange=exchange)
    except SymbolFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class AutoProposeRequest(BaseModel):
    """AI-decides proposal — same as ProposeRequest but the AI picks the template."""

    risk_profile: BotRiskProfile = BotRiskProfile.BALANCED
    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    backend: str | None = Field(default=None, max_length=24)
    exchange: str = Field(default="binance", min_length=1, max_length=32)
    interval: str = Field(default="1h", max_length=8)
    technical: dict[str, Any] | None = None
    news: dict[str, Any] | None = None
    fused: dict[str, Any] | None = None
    #: Output language for the prose fields (i18n P2); follows the UI locale.
    language: Language = DEFAULT_LANGUAGE


class ProposeRequest(BaseModel):
    """Operator-initiated plan proposal for one (template, risk profile) card."""

    template: BotTemplate = BotTemplate.ZONE_ACCUMULATE
    risk_profile: BotRiskProfile = BotRiskProfile.BALANCED
    requested_by: str = Field(default="operator", min_length=1, max_length=64)
    #: Per-proposal AI source override (dashboard dropdown); None = runtime default.
    backend: str | None = Field(default=None, max_length=24)
    exchange: str = Field(default="binance", min_length=1, max_length=32)
    #: Chart interval whose computed levels anchor the ladder (chart parity).
    interval: str = Field(default="1h", max_length=8)
    #: Cached dashboard AI reads, forwarded as extra evidence (never re-run here).
    technical: dict[str, Any] | None = None
    news: dict[str, Any] | None = None
    fused: dict[str, Any] | None = None
    #: Output language for the prose fields (i18n P2); follows the UI locale.
    language: Language = DEFAULT_LANGUAGE


@router.get("/catalog", summary="Templates, risk profiles and presets for the bot cards")
async def catalog() -> dict[str, Any]:
    ctx = _get_ctx()
    return {
        "templates": [
            {"template": template.value, "enabled": template in ENABLED_TEMPLATES} for template in BotTemplate
        ],
        "risk_profiles": {
            profile.value: {
                "capital_fraction": preset.capital_fraction,
                "entry_tranches": list(preset.entry_tranches),
                "exit_tranches": list(preset.exit_tranches),
                "stop_atr_mult": preset.stop_atr_mult,
                "min_reward_risk": preset.min_reward_risk,
                "time_stop_bars": preset.time_stop_bars,
                "envelope": preset.envelope.model_dump(mode="json"),
            }
            for profile, preset in RISK_PRESETS.items()
        },
        "backends": list(ctx.allowed_backends),
        "default_backend": ctx.default_backend,
        "available": ctx.planner is not None,
    }


@router.post("/{symbol}/propose", summary="Propose one validated laddered plan for a pair")
async def propose(symbol: str, body: ProposeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    if ctx.planner is None:
        raise HTTPException(status_code=503, detail="AI plan backend unavailable")
    req = body or ProposeRequest()
    if req.backend is not None and req.backend not in ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {req.backend!r} not available; available: {list(ctx.allowed_backends)}",
        )
    if req.template not in ENABLED_TEMPLATES:
        raise HTTPException(status_code=422, detail=f"template {req.template.value!r} is not enabled yet")
    if req.interval not in _ALLOWED_INTERVALS:
        raise HTTPException(
            status_code=422, detail=f"unsupported interval {req.interval!r}; supported: {_ALLOWED_INTERVALS}"
        )
    exchange = req.exchange.strip().lower()
    pair = _normalize_symbol(symbol, exchange=exchange)
    preset = get_preset(req.risk_profile)

    try:
        context = await ctx.builder.build(symbol=pair, exchange=exchange, interval=req.interval)
    except PairContextError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        plan, source, meta = await ctx.planner.propose(
            context,
            template=req.template,
            preset=preset,
            technical=req.technical,
            news=req.news,
            fused=req.fused,
            requested_backend=req.backend,
            language=req.language,
        )
    except PlanProposalError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "message": "no acceptable plan could be produced — re-run or adjust the risk profile",
                "violations": [{"code": v.code, "message": v.message} for v in exc.violations],
            },
        ) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — LLM backends fail in arbitrary ways
        logger.error("bot_plan_propose_failed", symbol=pair, error=str(exc), error_type=type(exc).__name__)
        raise HTTPException(
            status_code=502,
            detail=f"AI backend returned an unusable result ({type(exc).__name__}) — re-run the proposal",
        ) from exc

    logger.info(
        "bot_plan_served",
        symbol=pair,
        exchange=exchange,
        template=req.template.value,
        risk_profile=req.risk_profile.value,
        source=source,
        requested_by=req.requested_by,
        backend=meta["backend"],
    )
    return {
        "kind": "bot_plan",
        "symbol": pair,
        "exchange": exchange,
        "interval": req.interval,
        "template": req.template.value,
        "risk_profile": req.risk_profile.value,
        "source": source,
        "last_close": context.last_close,
        "levels_included": context.levels is not None,
        "news_count": len(context.articles),
        "plan": plan.model_dump(mode="json"),
        "envelope": preset.envelope.model_dump(mode="json"),
        "snapshot_generated_at": context.generated_at.isoformat(),
        **meta,
    }


@router.post("/{symbol}/auto", summary="AI-decides: pick the best strategy for the pair, then propose a plan")
async def auto_propose(symbol: str, body: AutoProposeRequest | None = None) -> dict[str, Any]:
    ctx = _get_ctx()
    if ctx.planner is None:
        raise HTTPException(status_code=503, detail="AI plan backend unavailable")
    req = body or AutoProposeRequest()
    if req.backend is not None and req.backend not in ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {req.backend!r} not available; available: {list(ctx.allowed_backends)}",
        )
    if req.interval not in _ALLOWED_INTERVALS:
        raise HTTPException(
            status_code=422, detail=f"unsupported interval {req.interval!r}; supported: {_ALLOWED_INTERVALS}"
        )
    exchange = req.exchange.strip().lower()
    pair = _normalize_symbol(symbol, exchange=exchange)
    preset = get_preset(req.risk_profile)

    try:
        context = await ctx.builder.build(symbol=pair, exchange=exchange, interval=req.interval)
    except PairContextError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        plan, template, rationale, source, meta = await ctx.planner.auto_propose(
            context,
            preset=preset,
            allowed=list(SELECTABLE_TEMPLATES),
            technical=req.technical,
            news=req.news,
            fused=req.fused,
            requested_backend=req.backend,
            language=req.language,
        )
    except PlanProposalError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "message": "no acceptable plan could be produced — re-run or adjust the risk profile",
                "violations": [{"code": v.code, "message": v.message} for v in exc.violations],
            },
        ) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — LLM backends fail in arbitrary ways
        logger.error("bot_plan_auto_failed", symbol=pair, error=str(exc), error_type=type(exc).__name__)
        raise HTTPException(
            status_code=502,
            detail=f"AI backend returned an unusable result ({type(exc).__name__}) — re-run the proposal",
        ) from exc

    logger.info(
        "bot_plan_auto_served",
        symbol=pair,
        exchange=exchange,
        template=template.value,
        risk_profile=req.risk_profile.value,
        source=source,
        requested_by=req.requested_by,
        backend=meta["backend"],
    )
    return {
        "kind": "bot_plan",
        "symbol": pair,
        "exchange": exchange,
        "interval": req.interval,
        "template": template.value,
        "risk_profile": req.risk_profile.value,
        "source": source,
        "selected_template": template.value,
        "selection_rationale": rationale,
        "last_close": context.last_close,
        "levels_included": context.levels is not None,
        "news_count": len(context.articles),
        "plan": plan.model_dump(mode="json"),
        "envelope": preset.envelope.model_dump(mode="json"),
        "snapshot_generated_at": context.generated_at.isoformat(),
        **meta,
    }
