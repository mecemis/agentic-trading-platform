"""Every AI feature is wired to its own job's pick."""

from __future__ import annotations

from typing import Any

import pytest
from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.market_analysis.wiring import build_market_analysis
from llm_research_svc.narrative_analysis.wiring import build_narrative_analysis
from llm_research_svc.news.wiring import build_news
from llm_research_svc.squeeze_analysis.wiring import build_squeeze_analysis
from llm_research_svc.strategy_draft.wiring import build_strategy_draft
from llm_research_svc.task_llm import InMemoryTaskStore, TaskChoice, TaskRouting
from platform_llm.base import MockLLMClient
from platform_llm.registry import BackendSpec, LLMBackendRegistry

pytestmark = pytest.mark.unit


def _routing(task: str) -> tuple[TaskRouting, LLMBackendRegistry, ResearchControl]:
    registry = LLMBackendRegistry(
        specs={
            "ollama": BackendSpec(name="ollama", client=MockLLMClient(), default_model="q", allowed_models=("q",)),
            "codex": BackendSpec(name="codex", client=MockLLMClient(), default_model="c1", allowed_models=("c1", "c2")),
        },
        default_backend="ollama",
    )
    control = ResearchControl(
        session_factory=None,  # type: ignore[arg-type] — no DB in these tests
        default_enabled=True,
        default_model="q",
        allowed_models=["q"],
        default_backend="ollama",
        models_by_backend=registry.models_by_backend(),
        default_models=registry.default_models(),
    )
    store = InMemoryTaskStore({task: TaskChoice(backend="codex", model="c2")})
    return TaskRouting(registry=registry, control=control, store=store), registry, control


async def _picked(resolver: Any) -> tuple[str, str]:
    _, model, backend = await resolver(None)
    return backend, model


@pytest.mark.parametrize(
    ("task", "build"),
    [
        ("market_analysis", build_market_analysis),
        ("squeeze_analysis", build_squeeze_analysis),
        ("narrative_analysis", build_narrative_analysis),
    ],
)
async def test_each_analysis_runs_on_its_own_jobs_pick(task: str, build: Any) -> None:
    routing, registry, control = _routing(task)
    await routing.load()

    ctx = build(LLMResearchSettings(), session_factory=None, registry=registry, control=control, routing=routing)

    assert await _picked(ctx.analyzer._resolve_backend) == ("codex", "c2")


async def test_the_narrative_window_shows_its_jobs_source_as_current() -> None:
    routing, registry, control = _routing("narrative_analysis")
    await routing.load()

    ctx = build_narrative_analysis(
        LLMResearchSettings(), session_factory=None, registry=registry, control=control, routing=routing
    )

    assert ctx.current_backend is not None
    assert await ctx.current_backend() == "codex"


async def test_strategy_drafts_run_on_their_own_jobs_pick() -> None:
    routing, registry, control = _routing("strategy_draft")
    await routing.load()

    ctx = build_strategy_draft(registry=registry, control=control, routing=routing)

    assert ctx.drafter is not None
    assert await _picked(ctx.drafter._resolve_backend) == ("codex", "c2")


@pytest.mark.parametrize(("task", "other"), [("news_analysis", "news_synthesis"), ("news_synthesis", "news_analysis")])
async def test_news_analysis_and_the_news_summary_are_picked_apart(task: str, other: str) -> None:
    routing, registry, control = _routing(task)
    await routing.load()

    news = build_news(LLMResearchSettings(), session_factory=None, registry=registry, control=control, routing=routing)

    assert news.analysis_worker is not None
    assert news.api_context.synthesizer is not None
    resolvers = {
        "news_analysis": news.analysis_worker._resolve_backend,
        "news_synthesis": news.api_context.synthesizer._resolve_backend,
    }
    assert await _picked(resolvers[task]) == ("codex", "c2")
    assert await _picked(resolvers[other]) == ("ollama", "q")


async def test_news_labelling_runs_on_its_own_jobs_pick_and_client() -> None:
    from llm_research_svc.wiring import classifier_for_job

    routing, registry, _ = _routing("classify")
    await routing.load()

    classifier, backend, model = await classifier_for_job(LLMResearchSettings(), routing)

    assert (backend, model) == ("codex", "c2")
    assert classifier._llm is registry.spec("codex").client
    assert classifier._classify_model == "c2"
    assert classifier._critique_model == "c2"
