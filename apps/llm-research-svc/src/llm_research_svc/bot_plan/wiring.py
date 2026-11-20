"""Composition root for the bot-plan feature.

Mirrors ``market_analysis.wiring``: the same AI-source switch (per-request
override → runtime control → default) and the same graceful degradation —
without an LLM registry the endpoints report 503 while the catalog and
context gathering still initialize.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.bot_plan.api import BotPlanContext
from llm_research_svc.bot_plan.planner import BotPlanner
from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.registry import LLMBackendRegistry
from llm_research_svc.market_analysis.context import PairContextBuilder
from llm_research_svc.news.store import PostgresNewsStore
from platform_observability import get_logger

logger = get_logger(__name__)


def build_bot_plan(
    settings: LLMResearchSettings,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    registry: LLMBackendRegistry | None = None,
    control: ResearchControl | None = None,
) -> BotPlanContext:
    """Assemble the bot-plan context.

    ``registry`` + ``control`` make the planner backend-switchable at runtime;
    without them the propose endpoint reports 503 (catalog still works).
    """
    builder = PairContextBuilder(
        session_factory=session_factory,
        news_store=PostgresNewsStore(session_factory=session_factory),
        market_data_url=settings.market_data_url,
    )

    planner: BotPlanner | None = None
    allowed: tuple[str, ...] = ()
    default_backend: str = settings.llm_backend
    if registry is not None and control is not None:
        allowed = tuple(registry.available())
        default_backend = registry.default_backend

        async def _resolve_backend(requested: str | None) -> tuple[LLMClient, str, str]:
            state = await control.get_state()
            available = registry.available()
            backend = requested if requested in available else state.backend
            if backend not in available:
                backend = registry.default_backend
            # The control's model choice applies only to the control's own backend;
            # other backends use their configured defaults.
            model = state.model if backend == state.backend else None
            return registry.resolve(backend, model)

        planner = BotPlanner(
            resolve_backend=_resolve_backend,
            prompt_version=f"bot-plan-{settings.prompt_version}",
            max_tokens=settings.bot_plan_max_tokens,
            maker_fee_bps=settings.bot_plan_maker_fee_bps,
            stop_exit_fee_bps=settings.bot_plan_stop_exit_fee_bps,
        )
    else:
        logger.warning("bot_plan_unavailable_no_llm_backend")

    return BotPlanContext(
        builder=builder,
        planner=planner,
        default_backend=default_backend,
        allowed_backends=allowed,
    )
