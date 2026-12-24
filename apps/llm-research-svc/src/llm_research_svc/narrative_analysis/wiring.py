"""Composition root for the narrative-analysis feature.

Builds the snapshot reader + analyzer + API context from the service's existing
LLM registry and runtime control, so the AI-source switch (per-request override
→ control → default) behaves exactly like the news feature. The analyzer is
``None`` when no LLM backend is reachable — the endpoints then report 503.
"""

from __future__ import annotations

from platform_llm.registry import LLMBackendRegistry
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.narrative_analysis.analyzer import NarrativeAnalyzer
from llm_research_svc.narrative_analysis.api import NarrativeAnalysisContext
from llm_research_svc.narrative_analysis.snapshot import SnapshotReader
from llm_research_svc.task_llm import TaskRouting, WindowSource, routing_for
from platform_observability import get_logger

logger = get_logger(__name__)


def build_narrative_analysis(
    settings: LLMResearchSettings,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    registry: LLMBackendRegistry | None = None,
    control: ResearchControl | None = None,
    routing: TaskRouting | None = None,
) -> NarrativeAnalysisContext:
    """Assemble the narrative-analysis context.

    ``registry`` + ``control`` make the analyzer backend-switchable at runtime;
    without them the endpoints report 503 (the snapshot reader still initializes).
    """
    reader = SnapshotReader(session_factory=session_factory)

    analyzer: NarrativeAnalyzer | None = None
    allowed: tuple[str, ...] = ()
    default_backend: str = settings.llm_backend
    window: WindowSource | None = None
    models: dict[str, list[str]] = {}
    if registry is not None and control is not None:
        allowed = tuple(registry.available())
        models = registry.models_by_backend()
        default_backend = registry.default_backend

        jobs = routing_for(routing, registry, control)
        window = jobs.window_source("narrative_analysis")
        analyzer = NarrativeAnalyzer(
            resolve_backend=jobs.resolver("narrative_analysis"),
            prompt_version=f"narrative-{settings.prompt_version}",
        )
    else:
        logger.warning("narrative_analysis_unavailable_no_llm_backend")

    return NarrativeAnalysisContext(
        reader=reader,
        analyzer=analyzer,
        default_backend=default_backend,
        window=window,
        models=models,
        allowed_backends=allowed,
    )
