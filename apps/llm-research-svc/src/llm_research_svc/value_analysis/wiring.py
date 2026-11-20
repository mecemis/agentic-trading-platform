"""Composition root for the value-analysis feature.

Mirrors ``fund_analysis.wiring``: the context comes over HTTP from
market-data-svc (never a cross-service DB read) and the backend switch resolves
per-request override -> runtime control -> registry default, so the AI-source
dropdown behaves identically across every analysis on the platform.
"""

from __future__ import annotations

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.registry import LLMBackendRegistry
from llm_research_svc.value_analysis.analyzer import ValueAnalyzer
from llm_research_svc.value_analysis.api import ValueAnalysisContext
from llm_research_svc.value_analysis.context import ValueContextBuilder
from platform_observability import get_logger

logger = get_logger(__name__)


def build_value_analysis(
    settings: LLMResearchSettings,
    *,
    registry: LLMBackendRegistry | None = None,
    control: ResearchControl | None = None,
) -> ValueAnalysisContext:
    """Assemble the value-analysis context."""
    builder = ValueContextBuilder(market_data_url=settings.market_data_url)

    analyzer: ValueAnalyzer | None = None
    allowed: tuple[str, ...] = ()
    default_backend: str = settings.llm_backend
    models: dict[str, list[str]] = {}

    if registry is not None and control is not None:
        allowed = tuple(registry.available())
        models = registry.models_by_backend()
        default_backend = registry.default_backend

        async def _resolve_backend(requested: str | None) -> tuple[LLMClient, str, str]:
            state = await control.get_state()
            available = registry.available()
            backend = requested if requested in available else state.backend
            if backend not in available:
                backend = registry.default_backend
            model = state.model if backend == state.backend else None
            return registry.resolve(backend, model)

        analyzer = ValueAnalyzer(
            resolve_backend=_resolve_backend,
            prompt_version=f"value-read-{settings.prompt_version}",
        )
    else:
        logger.info("value_analysis_without_llm", reason="no registry/control wired")

    return ValueAnalysisContext(
        builder=builder,
        analyzer=analyzer,
        default_backend=default_backend,
        models=models,
        allowed_backends=allowed,
    )
