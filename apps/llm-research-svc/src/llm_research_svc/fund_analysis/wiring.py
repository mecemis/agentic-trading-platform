"""Composition root for the fund-analysis feature.

Mirrors ``equity_sector_analysis.wiring``: the context comes over HTTP from
market-data-svc (never a cross-service DB read) and the backend switch resolves
per-request override -> runtime control -> registry default, so the AI-source
dropdown behaves identically across every analysis on the platform.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.fund_analysis.analyzer import FundAnalyzer
from llm_research_svc.fund_analysis.api import FundAnalysisContext
from llm_research_svc.fund_analysis.context import FundContextBuilder
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.registry import LLMBackendRegistry
from platform_observability import get_logger

logger = get_logger(__name__)


def build_fund_analysis(
    settings: LLMResearchSettings,
    *,
    registry: LLMBackendRegistry | None = None,
    control: ResearchControl | None = None,
) -> FundAnalysisContext:
    """Assemble the fund-analysis context."""
    builder = FundContextBuilder(market_data_url=settings.market_data_url)

    analyzer: FundAnalyzer | None = None
    allowed: tuple[str, ...] = ()
    default_backend: str = settings.llm_backend
    current_backend: Callable[[], Awaitable[str]] | None = None
    models: dict[str, list[str]] = {}
    if registry is not None and control is not None:
        allowed = tuple(registry.available())
        models = registry.models_by_backend()
        default_backend = registry.default_backend

        async def _resolve_backend(
            requested: str | None, requested_model: str | None = None
        ) -> tuple[LLMClient, str, str]:
            state = await control.get_state()
            available = registry.available()
            backend = requested if requested in available else state.backend
            if backend not in available:
                backend = registry.default_backend
            # An explicit choice wins, but only if that backend accepts it —
            # a model name from another backend would resolve to something the
            # operator did not pick.
            if requested_model and requested_model in registry.spec(backend).allowed_models:
                return registry.resolve(backend, requested_model)
            model = state.model if backend == state.backend else None
            return registry.resolve(backend, model)

        async def _current_backend() -> str:
            """What a request with no override resolves to, right now.

            Mirrors the fallback in ``_resolve_backend`` exactly: the control's
            choice unless it names a backend that is no longer available.
            """
            state = await control.get_state()
            return state.backend if state.backend in registry.available() else registry.default_backend

        current_backend = _current_backend
        analyzer = FundAnalyzer(
            resolve_backend=_resolve_backend,
            prompt_version=f"fund-{settings.prompt_version}",
        )
    else:
        logger.info("fund_analysis_without_llm", reason="no registry/control wired")

    return FundAnalysisContext(
        builder=builder,
        analyzer=analyzer,
        default_backend=default_backend,
        current_backend=current_backend,
        models=models,
        allowed_backends=allowed,
    )
