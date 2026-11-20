"""Composition root for the market-analysis feature.

Builds the pair-context builder + analyzer + API context from the service's
existing LLM registry and runtime control, so the AI-source switch
(per-request override → control → default) behaves exactly like the news and
narrative features. The analyzer is ``None`` when no LLM backend is reachable
— the endpoints then report 503 (context gathering still initializes).
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.registry import LLMBackendRegistry
from llm_research_svc.market_analysis.analyzer import MarketPairAnalyzer
from llm_research_svc.market_analysis.api import MarketAnalysisContext
from llm_research_svc.market_analysis.context import PairContextBuilder
from llm_research_svc.news.store import PostgresNewsStore
from platform_observability import get_logger

logger = get_logger(__name__)


def build_market_analysis(
    settings: LLMResearchSettings,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    registry: LLMBackendRegistry | None = None,
    control: ResearchControl | None = None,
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

        analyzer = MarketPairAnalyzer(
            resolve_backend=_resolve_backend,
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
    )
