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


def _window_client(task: str, registry: LLMBackendRegistry, control: ResearchControl, routing: TaskRouting) -> Any:
    """A test client serving the feature API that owns ``task``, wired as the service wires it."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from llm_research_svc.market_analysis import api as market_api
    from llm_research_svc.narrative_analysis import api as narrative_api
    from llm_research_svc.news import api as news_api
    from llm_research_svc.squeeze_analysis import api as squeeze_api
    from llm_research_svc.strategy_draft import api as draft_api

    settings = LLMResearchSettings()
    deps: dict[str, Any] = {"registry": registry, "control": control, "routing": routing}
    app = FastAPI()
    if task == "market_analysis":
        market_api.init_market_analysis_api(build_market_analysis(settings, session_factory=None, **deps))
        app.include_router(market_api.router)
    elif task == "squeeze_analysis":
        squeeze_api.init_squeeze_analysis_api(build_squeeze_analysis(settings, session_factory=None, **deps))
        app.include_router(squeeze_api.router)
    elif task == "narrative_analysis":
        narrative_api.init_narrative_analysis_api(build_narrative_analysis(settings, session_factory=None, **deps))
        app.include_router(narrative_api.router)
    elif task in ("news_analysis", "news_synthesis"):
        news_api.init_news_api(build_news(settings, session_factory=None, **deps).api_context)
        app.include_router(news_api.router)
    else:
        draft_api.init_strategy_draft_api(build_strategy_draft(**deps))
        app.include_router(draft_api.router)
    return TestClient(app)


@pytest.mark.parametrize(
    ("task", "path"),
    [
        ("market_analysis", "/market-analysis/backends"),
        ("squeeze_analysis", "/squeeze-analysis/backends"),
        ("narrative_analysis", "/narrative-analysis/backends"),
        ("news_analysis", "/news/backends?job=analysis"),
        ("news_synthesis", "/news/backends?job=synthesis"),
        ("strategy_draft", "/strategy-draft/backends"),
    ],
)
async def test_each_window_starts_from_its_jobs_pick(task: str, path: str) -> None:
    routing, registry, control = _routing(task)
    await routing.load()

    body = _window_client(task, registry, control, routing).get(path).json()

    assert body == {
        "backends": ["ollama", "codex"],
        "models": {"ollama": ["q"], "codex": ["c1", "c2"]},
        "default": "codex",
        "default_model": "c2",
        "available": True,
    }


async def test_the_news_window_list_refuses_a_job_it_does_not_serve() -> None:
    routing, registry, control = _routing("news_analysis")
    await routing.load()

    assert (
        _window_client("news_analysis", registry, control, routing).get("/news/backends?job=tarot").status_code == 422
    )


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
