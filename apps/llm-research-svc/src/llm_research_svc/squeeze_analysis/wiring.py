"""Composition root for the squeeze-analysis feature.

Mirrors ``market_analysis.wiring``: builds the context builder + analyzer from
the service's existing LLM registry and runtime control, so the AI-source switch
(per-request override → control → default) behaves identically across features.
The analyzer is ``None`` when no LLM backend is reachable — the endpoints then
report 503, while context gathering still initializes.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.registry import LLMBackendRegistry
from llm_research_svc.news.store import PostgresNewsStore
from llm_research_svc.squeeze_analysis.analyzer import SqueezeAnalyzer
from llm_research_svc.squeeze_analysis.api import SqueezeAnalysisContext
from llm_research_svc.squeeze_analysis.context import SqueezeContextBuilder
from platform_observability import get_logger

logger = get_logger(__name__)


def build_squeeze_analysis(
    settings: LLMResearchSettings,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    registry: LLMBackendRegistry | None = None,
    control: ResearchControl | None = None,
) -> SqueezeAnalysisContext:
    """Assemble the squeeze-analysis context."""
    builder = SqueezeContextBuilder(
        news_store=PostgresNewsStore(session_factory=session_factory),
        market_data_url=settings.market_data_url,
    )

    analyzer: SqueezeAnalyzer | None = None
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
            model = state.model if backend == state.backend else None
            return registry.resolve(backend, model)

        analyzer = SqueezeAnalyzer(
            resolve_backend=_resolve_backend,
            prompt_version=f"squeeze-{settings.prompt_version}",
            max_tokens=settings.market_analysis_max_tokens,
        )
    else:
        logger.warning("squeeze_analysis_unavailable_no_llm_backend")

    return SqueezeAnalysisContext(
        builder=builder,
        analyzer=analyzer,
        default_backend=default_backend,
        allowed_backends=allowed,
    )
