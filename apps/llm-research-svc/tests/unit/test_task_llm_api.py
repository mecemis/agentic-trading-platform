"""The AI-jobs endpoints: list every job, set or clear one, and read one for the advisor."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from llm_research_svc import main as research_main
from llm_research_svc.control import ResearchControl
from llm_research_svc.sources import InMemorySourceStore, SourceManager
from llm_research_svc.task_llm import InMemoryTaskStore, TaskRouting
from platform_llm.base import MockLLMClient
from platform_llm.custom_sources import CustomSource
from platform_llm.metrics import llm_metrics
from platform_llm.registry import BackendSpec, LLMBackendRegistry

pytestmark = pytest.mark.unit


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    registry = LLMBackendRegistry(
        specs={"ollama": BackendSpec(name="ollama", client=MockLLMClient(), default_model="q", allowed_models=("q",))},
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
    routing = TaskRouting(registry=registry, control=control, store=InMemoryTaskStore())
    manager = SourceManager(
        store=InMemorySourceStore(),
        registry=registry,
        control=control,
        tasks=routing,
        timeout_s=30.0,
        metrics=llm_metrics("test_task_llm_api"),
        environ={},
    )
    monkeypatch.setattr(research_main, "_control", control)
    monkeypatch.setattr(research_main, "_registry", registry)
    monkeypatch.setattr(research_main, "_sources", manager)
    monkeypatch.setattr(research_main, "_tasks", routing)
    test_client = TestClient(research_main.create_app())
    test_client.put("/sources/groq", json={"base_url": "https://api.groq.com/openai/v1", "models": ["g1", "g2"]})
    return test_client


def test_every_job_is_listed_on_the_general_choice_at_first(client: TestClient) -> None:
    body = client.get("/control/tasks").json()

    rows = {row["task"]: row for row in body["tasks"]}
    assert "advisor" in rows
    assert rows["advisor"]["backend"] is None
    assert rows["advisor"]["effective_backend"] == "ollama"


def test_a_job_is_given_its_own_source_and_model(client: TestClient) -> None:
    response = client.put("/control/tasks/advisor", json={"backend": "groq", "model": "g2"})

    assert response.status_code == 200, response.text
    rows = {row["task"]: row for row in response.json()["tasks"]}
    assert (rows["advisor"]["effective_backend"], rows["advisor"]["effective_model"]) == ("groq", "g2")


def test_clearing_a_job_returns_it_to_the_general_choice(client: TestClient) -> None:
    client.put("/control/tasks/advisor", json={"backend": "groq", "model": "g2"})

    response = client.put("/control/tasks/advisor", json={"backend": None, "model": None})

    rows = {row["task"]: row for row in response.json()["tasks"]}
    assert rows["advisor"]["backend"] is None
    assert rows["advisor"]["effective_backend"] == "ollama"


def test_an_unknown_job_is_404(client: TestClient) -> None:
    assert client.put("/control/tasks/trading", json={"backend": "groq"}).status_code == 404
    assert client.get("/control/tasks/trading").status_code == 404


def test_a_source_or_model_that_is_not_offered_is_400(client: TestClient) -> None:
    assert client.put("/control/tasks/advisor", json={"backend": "anthropic"}).status_code == 400
    assert client.put("/control/tasks/advisor", json={"backend": "groq", "model": "q"}).status_code == 400


def test_one_job_reports_an_added_sources_definition_but_no_key(client: TestClient) -> None:
    client.put("/control/tasks/advisor", json={"backend": "groq", "model": "g2"})

    body = client.get("/control/tasks/advisor").json()

    assert body["effective_backend"] == "groq"
    assert body["effective_model"] == "g2"
    assert CustomSource.model_validate(body["source"]).base_url == "https://api.groq.com/openai/v1"
    assert "key" not in str(body["source"]).lower()


def test_one_job_on_a_built_in_backend_carries_no_source(client: TestClient) -> None:
    body = client.get("/control/tasks/advisor").json()

    assert body["effective_backend"] == "ollama"
    assert body["source"] is None


def test_jobs_answer_503_before_the_service_has_started(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(research_main, "_tasks", None)

    assert TestClient(research_main.create_app()).get("/control/tasks").status_code == 503
