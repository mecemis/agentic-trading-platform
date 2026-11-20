"""Composition root for the equity-sector-analysis feature.

Mirrors ``squeeze_analysis.wiring``: the context comes over HTTP from
market-data-svc (never a cross-service DB read) and the backend switch resolves
per-request override -> runtime control -> registry default, so the AI-source
dropdown behaves identically across every analysis on the platform.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.equity_sector_analysis.analyzer import EquitySectorAnalyzer
from llm_research_svc.equity_sector_analysis.api import EquitySectorAnalysisContext
from llm_research_svc.equity_sector_analysis.context import EquitySectorContextBuilder
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.registry import LLMBackendRegistry
from llm_research_svc.news.store import PostgresNewsStore
from platform_observability import get_logger

logger = get_logger(__name__)


def build_equity_sector_analysis(
    settings: LLMResearchSettings,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    registry: LLMBackendRegistry | None = None,
    control: ResearchControl | None = None,
) -> EquitySectorAnalysisContext:
    """Assemble the equity-sector-analysis context."""
    builder = EquitySectorContextBuilder(
        news_store=PostgresNewsStore(session_factory=session_factory),
        market_data_url=settings.market_data_url,
    )

    analyzer: EquitySectorAnalyzer | None = None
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

        analyzer = EquitySectorAnalyzer(
            resolve_backend=_resolve_backend,
            prompt_version=f"equity-sector-{settings.prompt_version}",
        )
    else:
        logger.info("equity_sector_analysis_without_llm", reason="no registry/control wired")

    return EquitySectorAnalysisContext(
        builder=builder,
        analyzer=analyzer,
        default_backend=default_backend,
        allowed_backends=allowed,
    )
