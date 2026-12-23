"""Composition root: the drafter on the service's backend registry and runtime control.

The backend is picked as for market analysis: the request's choice when it is
available, else the control's, else the registry default.
"""

from __future__ import annotations

from platform_llm.base import LLMClient
from platform_llm.registry import LLMBackendRegistry

from llm_research_svc.control import ResearchControl
from llm_research_svc.strategy_draft.analyzer import StrategyDrafter
from llm_research_svc.strategy_draft.api import StrategyDraftContext
from platform_observability import get_logger

logger = get_logger(__name__)


def build_strategy_draft(
    *, registry: LLMBackendRegistry | None = None, control: ResearchControl | None = None
) -> StrategyDraftContext:
    if registry is None or control is None:
        logger.warning("strategy_draft_unavailable_no_llm_backend")
        return StrategyDraftContext(drafter=None)

    async def resolve(requested: str | None) -> tuple[LLMClient, str, str]:
        state = await control.get_state()
        available = registry.available()
        backend = requested if requested in available else state.backend
        if backend not in available:
            backend = registry.default_backend
        model = state.model if backend == state.backend else None
        return registry.resolve(backend, model)

    return StrategyDraftContext(
        drafter=StrategyDrafter(resolve_backend=resolve), allowed_backends=tuple(registry.available())
    )
