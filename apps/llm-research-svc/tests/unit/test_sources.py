"""Operator-added LLM sources: stored, applied to the registry and the control."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from llm_research_svc import main as research_main
from llm_research_svc.control import ResearchControl
from llm_research_svc.sources import (
    InMemorySourceStore,
    SourceInUseError,
    SourceManager,
    SourceNotFoundError,
)
from llm_research_svc.task_llm import InMemoryTaskStore, TaskRouting
from platform_llm.base import MockLLMClient
from platform_llm.custom_sources import CustomSource
from platform_llm.metrics import llm_metrics
from platform_llm.registry import BackendSpec, LLMBackendRegistry

pytestmark = pytest.mark.unit


def _registry() -> LLMBackendRegistry:
    ollama = BackendSpec(name="ollama", client=MockLLMClient(), default_model="q", allowed_models=("q", "q2"))
    return LLMBackendRegistry(specs={"ollama": ollama}, default_backend="ollama")


def _control(registry: LLMBackendRegistry) -> ResearchControl:
    return ResearchControl(
        session_factory=None,  # type: ignore[arg-type] — no DB in these tests
        default_enabled=True,
        default_model="q",
        allowed_models=["q", "q2"],
        default_backend="ollama",
        models_by_backend=registry.models_by_backend(),
        default_models=registry.default_models(),
    )


def _manager(
    store: InMemorySourceStore | None = None, tasks: InMemoryTaskStore | None = None
) -> tuple[SourceManager, LLMBackendRegistry, ResearchControl]:
    registry = _registry()
    control = _control(registry)
    routing = TaskRouting(registry=registry, control=control, store=tasks or InMemoryTaskStore())
    manager = SourceManager(
        tasks=routing,
        store=store or InMemorySourceStore(),
        registry=registry,
        control=control,
        timeout_s=30.0,
        metrics=llm_metrics("test_sources"),
        environ={"LLM_KEY_GROQ": "secret-value"},
    )
    return manager, registry, control


def _groq(**over: object) -> CustomSource:
    fields: dict[str, object] = {"name": "groq", "base_url": "https://api.groq.com/openai/v1", "models": ["g1", "g2"]}
    fields.update(over)
    return CustomSource.model_validate(fields)


async def test_an_added_source_becomes_a_backend_the_control_accepts() -> None:
    manager, registry, control = _manager()

    await manager.upsert(_groq())

    assert "groq" in registry.available()
    assert control.models_by_backend["groq"] == ["g1", "g2"]
    assert control.default_models["groq"] == "g1"


async def test_sources_saved_earlier_are_applied_on_load() -> None:
    store = InMemorySourceStore([_groq()])
    manager, registry, control = _manager(store)

    await manager.load()

    assert "groq" in registry.available()
    assert "groq" in control.allowed_backends


async def test_the_view_reports_the_key_variable_and_whether_it_is_set_but_never_the_key() -> None:
    manager, _, _ = _manager()
    await manager.upsert(_groq())
    await manager.upsert(_groq(name="local-vllm", base_url="http://localhost:8000/v1", models=["m"]))

    view = {s["name"]: s for s in manager.view()}

    assert view["groq"]["key_env"] == "LLM_KEY_GROQ"
    assert view["groq"]["key_set"] is True
    assert view["local-vllm"]["key_set"] is False
    assert "secret-value" not in repr(view)


async def test_editing_a_source_replaces_its_models() -> None:
    manager, registry, _ = _manager()
    await manager.upsert(_groq())

    await manager.upsert(_groq(models=["g3"]))

    assert registry.models_by_backend()["groq"] == ["g3"]
    assert len(manager.view()) == 1


async def test_a_deleted_source_leaves_the_registry_and_the_control() -> None:
    manager, registry, control = _manager()
    await manager.upsert(_groq())

    await manager.delete("groq")

    assert "groq" not in registry.available()
    assert "groq" not in control.allowed_backends
    assert manager.view() == []


async def test_the_source_in_use_cannot_be_deleted() -> None:
    manager, _, control = _manager()
    await manager.upsert(_groq())
    control._state = control._state.__class__(enabled=True, model="g1", backend="groq")

    with pytest.raises(SourceInUseError):
        await manager.delete("groq")


async def test_deleting_an_unknown_source_says_so() -> None:
    manager, _, _ = _manager()

    with pytest.raises(SourceNotFoundError):
        await manager.delete("nope")


async def test_editing_the_source_in_use_drops_a_model_it_no_longer_offers() -> None:
    manager, _, control = _manager()
    await manager.upsert(_groq())
    control._state = control._state.__class__(enabled=True, model="g2", backend="groq")

    await manager.upsert(_groq(models=["g3"]))

    assert (await control.get_state()).model == "g3"


# --- HTTP surface ---------------------------------------------------------------


_STATE: dict[str, ResearchControl] = {}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    manager, _, control = _manager()
    monkeypatch.setattr(research_main, "_sources", manager)
    _STATE["control"] = control
    return TestClient(research_main.create_app())


def test_put_then_get_lists_the_source(client: TestClient) -> None:
    put = client.put("/sources/groq", json={"base_url": "https://api.groq.com/openai/v1", "models": ["g1"]})
    assert put.status_code == 200, put.text

    listed = client.get("/sources").json()
    assert [s["name"] for s in listed["sources"]] == ["groq"]
    assert listed["sources"][0]["key_env"] == "LLM_KEY_GROQ"


def test_an_invalid_source_is_refused_with_the_reason(client: TestClient) -> None:
    response = client.put("/sources/groq", json={"base_url": "file:///etc/passwd", "models": ["g1"]})

    assert response.status_code == 422
    assert "base_url" in response.text


def test_a_built_in_name_is_refused(client: TestClient) -> None:
    response = client.put("/sources/ollama", json={"base_url": "http://localhost:1/v1", "models": ["m"]})

    assert response.status_code == 422


def test_delete_unknown_is_404_and_delete_in_use_is_409(client: TestClient) -> None:
    assert client.delete("/sources/nope").status_code == 404

    client.put("/sources/groq", json={"base_url": "https://api.groq.com/openai/v1", "models": ["g1"]})
    control = _STATE["control"]
    control._state = control._state.__class__(enabled=True, model="g1", backend="groq")
    assert client.delete("/sources/groq").status_code == 409


def test_sources_answer_503_before_the_service_has_started(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(research_main, "_sources", None)

    assert TestClient(research_main.create_app()).get("/sources").status_code == 503


async def test_a_source_an_ai_job_runs_on_cannot_be_deleted() -> None:
    manager, _, _ = _manager()
    await manager.upsert(_groq())
    await manager.tasks.set("advisor", backend="groq", model="g2")

    with pytest.raises(SourceInUseError, match="advisor"):
        await manager.delete("groq")


async def test_a_sources_definition_is_looked_up_by_name() -> None:
    manager, _, _ = _manager()
    await manager.upsert(_groq())

    assert manager.source("groq") == _groq()
    assert manager.source("ollama") is None
