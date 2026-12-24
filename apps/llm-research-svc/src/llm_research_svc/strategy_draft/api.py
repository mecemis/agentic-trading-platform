"""HTTP API: ``POST /strategy-draft``. It drafts and stores nothing.

Proxied by the api-gateway as ``POST /api/v1/strategies/draft``; the
dashboard creates the strategy only when the user presses Add strategy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, HTTPException

from llm_research_svc.strategy_draft.analyzer import StrategyDrafter
from llm_research_svc.strategy_draft.models import DraftRequest, DraftResponse
from llm_research_svc.task_llm import WindowSource, backends_view
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(tags=["strategy-draft"])


@dataclass
class StrategyDraftContext:
    drafter: StrategyDrafter | None
    allowed_backends: tuple[str, ...] = ()
    #: The job's starting choices for the window (its pick, or the general
    #: one). None when no LLM backend is wired.
    window: WindowSource | None = None


_ctx: StrategyDraftContext | None = None


def init_strategy_draft_api(ctx: StrategyDraftContext) -> None:
    """Install the runtime context. Called once during service startup."""
    global _ctx  # noqa: PLW0603 — module singleton, as the other feature APIs
    _ctx = ctx


@router.get("/strategy-draft/backends", summary="Available AI backends for the draft window")
async def backends() -> dict[str, Any]:
    if _ctx is None:
        raise HTTPException(status_code=503, detail="strategy drafting not initialized")
    return await backends_view(
        _ctx.window, allowed=_ctx.allowed_backends, default="", available=_ctx.drafter is not None
    )


@router.post("/strategy-draft", summary="Draft a rules strategy from a description; stores nothing")
async def draft_strategy(request: DraftRequest) -> DraftResponse:
    if _ctx is None or _ctx.drafter is None:
        raise HTTPException(status_code=503, detail="AI backend unavailable")
    if request.backend is not None and request.backend not in _ctx.allowed_backends:
        raise HTTPException(
            status_code=422,
            detail=f"backend {request.backend!r} not available; available: {list(_ctx.allowed_backends)}",
        )
    try:
        return await _ctx.drafter.draft(request)
    except Exception as exc:  # noqa: BLE001 — LLM backends fail in arbitrary ways (timeouts, malformed output)
        logger.error("strategy_draft_failed", error=str(exc), error_type=type(exc).__name__)
        raise HTTPException(
            status_code=502, detail=f"AI backend returned an unusable result ({type(exc).__name__}); try again"
        ) from exc
