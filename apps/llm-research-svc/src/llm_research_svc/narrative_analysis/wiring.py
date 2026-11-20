"""Composition root for the narrative-analysis feature.

Builds the snapshot reader + analyzer + API context from the service's existing
LLM registry and runtime control, so the AI-source switch (per-request override
→ control → default) behaves exactly like the news feature. The analyzer is
``None`` when no LLM backend is reachable — the endpoints then report 503.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.registry import LLMBackendRegistry
from llm_research_svc.narrative_analysis.analyzer import NarrativeAnalyzer
from llm_research_svc.narrative_analysis.api import NarrativeAnalysisContext
from llm_research_svc.narrative_analysis.snapshot import SnapshotReader
from platform_observability import get_logger

logger = get_logger(__name__)


def build_narrative_analysis(
    settings: LLMResearchSettings,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    registry: LLMBackendRegistry | None = None,
    control: ResearchControl | None = None,
) -> NarrativeAnalysisContext:
    """Assemble the narrative-analysis context.

    ``registry`` + ``control`` make the analyzer backend-switchable at runtime;
    without them the endpoints report 503 (the snapshot reader still initializes).
    """
    reader = SnapshotReader(session_factory=session_factory)

    analyzer: NarrativeAnalyzer | None = None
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
            # The control's model choice applies only to the control's own backend;
            # other backends use their configured defaults.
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
        analyzer = NarrativeAnalyzer(
            resolve_backend=_resolve_backend,
            prompt_version=f"narrative-{settings.prompt_version}",
        )
    else:
        logger.warning("narrative_analysis_unavailable_no_llm_backend")

    return NarrativeAnalysisContext(
        reader=reader,
        analyzer=analyzer,
        default_backend=default_backend,
        current_backend=current_backend,
        models=models,
        allowed_backends=allowed,
    )
