"""Composition root: the drafter on the service's backend registry and runtime control.

The backend and model follow the ``strategy_draft`` job (see
:mod:`llm_research_svc.task_llm`): the request's choice when it is available,
else the job's own pick, else the general choice.
"""

from __future__ import annotations

from platform_llm.registry import LLMBackendRegistry

from llm_research_svc.control import ResearchControl
from llm_research_svc.strategy_draft.analyzer import StrategyDrafter
from llm_research_svc.strategy_draft.api import StrategyDraftContext
from llm_research_svc.task_llm import TaskRouting, routing_for
from platform_observability import get_logger

logger = get_logger(__name__)


def build_strategy_draft(
    *,
    registry: LLMBackendRegistry | None = None,
    control: ResearchControl | None = None,
    routing: TaskRouting | None = None,
) -> StrategyDraftContext:
    if registry is None or control is None:
        logger.warning("strategy_draft_unavailable_no_llm_backend")
        return StrategyDraftContext(drafter=None)

    jobs = routing_for(routing, registry, control)
    return StrategyDraftContext(
        drafter=StrategyDrafter(resolve_backend=jobs.resolver("strategy_draft")),
        allowed_backends=tuple(registry.available()),
        window=jobs.window_source("strategy_draft"),
    )
