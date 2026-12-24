"""Composition root for the market-analysis feature.

Builds the pair-context builder + analyzer + API context from the service's
existing LLM registry and runtime control, so the AI-source switch
(per-request override → control → default) behaves exactly like the news and
narrative features. The analyzer is ``None`` when no LLM backend is reachable
— the endpoints then report 503 (context gathering still initializes).
"""

from __future__ import annotations

from platform_llm.registry import LLMBackendRegistry
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.market_analysis.analyzer import MarketPairAnalyzer
from llm_research_svc.market_analysis.api import MarketAnalysisContext
from llm_research_svc.market_analysis.context import PairContextBuilder
from llm_research_svc.news.store import PostgresNewsStore
from llm_research_svc.task_llm import TaskRouting, WindowSource, routing_for
from platform_observability import get_logger

logger = get_logger(__name__)


def build_market_analysis(
    settings: LLMResearchSettings,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    registry: LLMBackendRegistry | None = None,
    control: ResearchControl | None = None,
    routing: TaskRouting | None = None,
) -> MarketAnalysisContext:
    """Assemble the market-analysis context.

    ``registry`` + ``control`` make the analyzer backend-switchable at runtime;
    without them the endpoints report 503 (the context builder still initializes).
    """
    builder = PairContextBuilder(
        session_factory=session_factory,
        news_store=PostgresNewsStore(session_factory=session_factory),
        market_data_url=settings.market_data_url,
    )

    analyzer: MarketPairAnalyzer | None = None
    allowed: tuple[str, ...] = ()
    default_backend: str = settings.llm_backend
    window: WindowSource | None = None
    if registry is not None and control is not None:
        allowed = tuple(registry.available())
        default_backend = registry.default_backend
        jobs = routing_for(routing, registry, control)
        window = jobs.window_source("market_analysis")

        analyzer = MarketPairAnalyzer(
            resolve_backend=jobs.resolver("market_analysis"),
            prompt_version=f"market-pair-{settings.prompt_version}",
            max_tokens=settings.market_analysis_max_tokens,
        )
    else:
        logger.warning("market_analysis_unavailable_no_llm_backend")

    return MarketAnalysisContext(
        builder=builder,
        analyzer=analyzer,
        default_backend=default_backend,
        allowed_backends=allowed,
        window=window,
    )
