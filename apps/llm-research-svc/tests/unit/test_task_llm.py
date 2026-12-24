"""Each AI job's own source and model, falling back to the general choice."""

from __future__ import annotations

import pytest
from llm_research_svc.control import BackendNotAllowedError, ModelNotAllowedError, ResearchControl
from llm_research_svc.task_llm import (
    TASKS,
    InMemoryTaskStore,
    TaskChoice,
    TaskRouting,
    UnknownTaskError,
)
from platform_llm.base import MockLLMClient
from platform_llm.registry import BackendSpec, LLMBackendRegistry

pytestmark = pytest.mark.unit

OLLAMA = MockLLMClient(model_id="ollama")
CODEX = MockLLMClient(model_id="codex")


def _registry() -> LLMBackendRegistry:
    return LLMBackendRegistry(
        specs={
            "ollama": BackendSpec(name="ollama", client=OLLAMA, default_model="q", allowed_models=("q", "q2")),
            "codex": BackendSpec(name="codex", client=CODEX, default_model="c1", allowed_models=("c1", "c2")),
        },
        default_backend="ollama",
    )


def _control(registry: LLMBackendRegistry) -> ResearchControl:
    return ResearchControl(
        session_factory=None,  # type: ignore[arg-type] — no DB in these tests
        default_enabled=True,
        default_model="q2",
        allowed_models=["q", "q2"],
        default_backend="ollama",
        models_by_backend=registry.models_by_backend(),
        default_models=registry.default_models(),
    )


def _routing(store: InMemoryTaskStore | None = None) -> tuple[TaskRouting, LLMBackendRegistry]:
    registry = _registry()
    routing = TaskRouting(registry=registry, control=_control(registry), store=store or InMemoryTaskStore())
    return routing, registry


def test_the_advisor_and_every_analysis_are_jobs() -> None:
    assert set(TASKS) == {
        "classify",
        "news_analysis",
        "news_synthesis",
        "market_analysis",
        "narrative_analysis",
        "squeeze_analysis",
        "strategy_draft",
        "advisor",
    }


async def test_a_job_without_its_own_pick_follows_the_general_choice() -> None:
    routing, _ = _routing()

    client, model, backend = await routing.resolver("market_analysis")()

    assert (client, model, backend) == (OLLAMA, "q2", "ollama")


async def test_a_job_with_its_own_pick_uses_it() -> None:
    routing, _ = _routing()
    await routing.set("market_analysis", backend="codex", model="c2")

    client, model, backend = await routing.resolver("market_analysis")()

    assert (client, model, backend) == (CODEX, "c2", "codex")


async def test_one_jobs_pick_leaves_the_others_on_the_general_choice() -> None:
    routing, _ = _routing()
    await routing.set("advisor", backend="codex", model="c2")

    _, model, backend = await routing.resolver("news_analysis")()

    assert (model, backend) == ("q2", "ollama")


async def test_a_pick_without_a_model_takes_the_sources_default() -> None:
    routing, _ = _routing()
    await routing.set("squeeze_analysis", backend="codex", model=None)

    assert await routing.effective("squeeze_analysis") == ("codex", "c1")


async def test_a_one_off_choice_in_the_analysis_window_beats_the_jobs_pick() -> None:
    routing, _ = _routing()
    await routing.set("market_analysis", backend="codex", model="c2")

    _, model, backend = await routing.resolver("market_analysis")("ollama", "q")

    assert (model, backend) == ("q", "ollama")


async def test_a_one_off_source_without_a_model_takes_that_sources_default() -> None:
    routing, _ = _routing()

    _, model, backend = await routing.resolver("market_analysis")("codex")

    assert (model, backend) == ("c1", "codex")


async def test_a_one_off_model_another_source_serves_is_not_used() -> None:
    routing, _ = _routing()

    _, model, backend = await routing.resolver("narrative_analysis")("codex", "q")

    assert (model, backend) == ("c1", "codex")


async def test_clearing_a_pick_returns_the_job_to_the_general_choice() -> None:
    routing, _ = _routing()
    await routing.set("advisor", backend="codex", model="c2")

    await routing.set("advisor", backend=None, model=None)

    assert routing.choice("advisor") is None
    assert await routing.effective("advisor") == ("ollama", "q2")


async def test_an_unknown_job_is_refused() -> None:
    routing, _ = _routing()

    with pytest.raises(UnknownTaskError):
        await routing.set("trading", backend="codex", model="c1")


async def test_a_source_that_is_not_offered_is_refused() -> None:
    routing, _ = _routing()

    with pytest.raises(BackendNotAllowedError):
        await routing.set("advisor", backend="anthropic", model=None)


async def test_a_model_the_source_does_not_serve_is_refused() -> None:
    routing, _ = _routing()

    with pytest.raises(ModelNotAllowedError):
        await routing.set("advisor", backend="codex", model="q")


async def test_picks_saved_earlier_are_applied_on_load() -> None:
    store = InMemoryTaskStore({"classify": TaskChoice(backend="codex", model="c2")})
    routing, _ = _routing(store)

    await routing.load()

    assert await routing.effective("classify") == ("codex", "c2")


async def test_a_saved_pick_whose_source_is_gone_falls_back_to_the_general_choice() -> None:
    store = InMemoryTaskStore({"classify": TaskChoice(backend="groq", model="g1")})
    routing, _ = _routing(store)

    await routing.load()

    assert await routing.effective("classify") == ("ollama", "q2")


async def test_a_saved_model_the_source_no_longer_serves_falls_back_to_its_default() -> None:
    store = InMemoryTaskStore({"classify": TaskChoice(backend="codex", model="retired")})
    routing, _ = _routing(store)

    await routing.load()

    assert await routing.effective("classify") == ("codex", "c1")


async def test_jobs_using_a_source_are_listed() -> None:
    routing, _ = _routing()
    await routing.set("advisor", backend="codex", model="c1")
    await routing.set("classify", backend="codex", model="c2")
    await routing.set("market_analysis", backend="ollama", model="q")

    assert routing.tasks_using("codex") == ["classify", "advisor"]


async def test_the_view_lists_every_job_with_its_pick_and_what_it_runs_on() -> None:
    routing, _ = _routing()
    await routing.set("advisor", backend="codex", model="c2")

    view = {row["task"]: row for row in await routing.view()}

    assert list(view) == list(TASKS)
    assert view["advisor"] == {
        "task": "advisor",
        "backend": "codex",
        "model": "c2",
        "effective_backend": "codex",
        "effective_model": "c2",
    }
    assert view["classify"] == {
        "task": "classify",
        "backend": None,
        "model": None,
        "effective_backend": "ollama",
        "effective_model": "q2",
    }


async def test_the_store_keeps_the_pick_and_forgets_a_cleared_one() -> None:
    store = InMemoryTaskStore()
    routing, _ = _routing(store)

    await routing.set("advisor", backend="codex", model="c2")
    assert await store.list() == {"advisor": TaskChoice(backend="codex", model="c2")}

    await routing.set("advisor", backend=None, model=None)
    assert await store.list() == {}


async def test_a_window_naming_the_jobs_own_source_keeps_the_jobs_model() -> None:
    routing, _ = _routing()
    await routing.set("market_analysis", backend="codex", model="c2")

    _, model, backend = await routing.resolver("market_analysis")("codex")

    assert (model, backend) == ("c2", "codex")


async def test_a_window_naming_the_general_source_keeps_the_general_model() -> None:
    routing, _ = _routing()

    _, model, backend = await routing.resolver("market_analysis")("ollama")

    assert (model, backend) == ("q2", "ollama")


async def test_a_window_starts_from_the_jobs_own_pick() -> None:
    routing, _ = _routing(InMemoryTaskStore({"market_analysis": TaskChoice(backend="codex", model="c2")}))
    await routing.load()

    window = await routing.window("market_analysis")

    assert window == {
        "backends": ["ollama", "codex"],
        "models": {"ollama": ["q", "q2"], "codex": ["c1", "c2"]},
        "default": "codex",
        "default_model": "c2",
    }


async def test_a_window_for_a_job_without_a_pick_starts_from_the_general_choice() -> None:
    routing, _ = _routing()

    window = await routing.window("squeeze_analysis")

    assert (window["default"], window["default_model"]) == ("ollama", "q2")


async def test_a_window_for_an_unknown_job_is_refused() -> None:
    routing, _ = _routing()

    with pytest.raises(UnknownTaskError):
        await routing.window("tarot")
