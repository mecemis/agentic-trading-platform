"""The advisor runs on the source and model picked for it in Settings, read per question."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from advisor_agent.conversation import SwitchingAdvisor
from advisor_agent.graph import Deps
from advisor_agent.model_choice import ModelChoice, ResearchModelChoice, client_for, research_llm_settings
from platform_llm.base import LLMClient, MockLLMClient
from platform_llm.custom_sources import CustomSource
from platform_rag.chunking import Chunk
from platform_rag.documents import SourceKind
from platform_rag.retrieval import Hit

pytestmark = pytest.mark.unit

URL = "http://research"
ROUTE = {"route": "corpus", "reason": "platform behaviour"}
ANSWER = {"answer": "New intents are rejected.", "citations": ["risk.py::kill"], "refused": False}
KILL = Chunk(
    "risk.py::kill", ("risk.py::kill",), SourceKind.DOCSTRING, "risk.py", "kill", "risk.py | kill", "text", 1, 2
)
GROQ = {"name": "groq", "base_url": "https://api.groq.com/openai/v1", "models": ["g1"], "structured_output": "prompt"}


class FixedRetriever:
    name = "fixed"

    def search(self, query: str, k: int) -> list[Hit]:
        return [Hit(KILL, 1.0)]


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _research(rows: list[dict[str, Any] | int]) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """Answers in turn: a dict is the job row, an int is an error status."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        row = rows[min(len(seen), len(rows)) - 1]
        if isinstance(row, int):
            return httpx.Response(row, json={"detail": "down"})
        return httpx.Response(200, json=row)

    return httpx.MockTransport(handler), seen


def _row(backend: str, model: str, source: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "task": "advisor",
        "backend": backend,
        "model": model,
        "effective_backend": backend,
        "effective_model": model,
        "source": source,
    }


async def test_the_advisors_pick_is_read_from_the_research_service() -> None:
    transport, seen = _research([_row("codex", "gpt-5.5")])

    choice = await ResearchModelChoice(URL, transport=transport).get()

    assert choice == ModelChoice(backend="codex", model="gpt-5.5", source=None)
    assert seen[0].url == httpx.URL(f"{URL}/control/tasks/advisor")


async def test_an_added_source_comes_with_its_definition() -> None:
    transport, _ = _research([_row("groq", "g1", GROQ)])

    choice = await ResearchModelChoice(URL, transport=transport).get()

    assert choice is not None
    assert choice.source == CustomSource.model_validate(GROQ)


async def test_the_pick_is_kept_for_a_few_seconds_then_read_again() -> None:
    transport, seen = _research([_row("codex", "a"), _row("codex", "b")])
    clock = _Clock()
    choice = ResearchModelChoice(URL, transport=transport, ttl_s=10.0, clock=clock)

    first = await choice.get()
    clock.now = 5.0
    cached = await choice.get()
    clock.now = 11.0
    fresh = await choice.get()

    assert first is not None and cached is not None and fresh is not None
    assert (first.model, cached.model, fresh.model) == ("a", "a", "b")
    assert len(seen) == 2


@pytest.mark.parametrize("failure", [503, 404])
async def test_an_unreachable_research_service_gives_no_pick(failure: int) -> None:
    transport, _ = _research([failure])

    assert await ResearchModelChoice(URL, transport=transport).get() is None


async def test_a_malformed_answer_gives_no_pick() -> None:
    transport, _ = _research([{"task": "advisor"}])

    assert await ResearchModelChoice(URL, transport=transport).get() is None


def test_an_added_source_is_reached_with_the_key_from_the_environment() -> None:
    choice = ModelChoice(backend="groq", model="g1", source=CustomSource.model_validate(GROQ))

    client = client_for(choice, environ={"LLM_KEY_GROQ": "k"})

    assert client is not None


def test_a_built_in_cli_is_reached_with_the_research_services_settings(tmp_path: Path) -> None:
    codex = tmp_path / "codex"
    codex.write_text("#!/bin/sh\n")
    codex.chmod(0o755)
    environ = {"LLM_RESEARCH_CODEX_CLI_PATH": str(codex)}
    settings = research_llm_settings(environ)

    assert settings.codex_cli_enabled is True
    assert settings.codex_cli_path == str(codex)
    assert client_for(ModelChoice(backend="codex", model="m", source=None), environ=environ) is not None


class _FixedChoice:
    def __init__(self, choices: list[ModelChoice | None]) -> None:
        self._choices = choices
        self.calls = 0

    async def get(self) -> ModelChoice | None:
        self.calls += 1
        return self._choices[min(self.calls, len(self._choices)) - 1]


def _switching(
    choices: list[ModelChoice | None], clients: dict[str, MockLLMClient], base: MockLLMClient
) -> tuple[SwitchingAdvisor, list[str]]:
    built: list[str] = []

    def build(choice: ModelChoice) -> LLMClient:
        built.append(choice.backend)
        if choice.backend not in clients:
            raise ValueError(f"backend {choice.backend!r} is not configured here")
        return clients[choice.backend]

    deps = Deps(client=base, router_model="env-router", answer_model="env-model", retriever=FixedRetriever())
    return SwitchingAdvisor(deps, _FixedChoice(choices), build_client=build), built


async def test_a_question_runs_on_the_picked_source_and_model() -> None:
    codex = MockLLMClient(responses=[ROUTE, ANSWER])
    advisor, _ = _switching([ModelChoice("codex", "gpt-5.5", None)], {"codex": codex}, MockLLMClient())

    result = await advisor.ask("t1", "What does the kill switch do?")

    assert result.answer is not None
    assert [call["model"] for call in codex.calls] == ["gpt-5.5", "gpt-5.5"]


async def test_without_a_pick_the_advisor_keeps_its_own_settings() -> None:
    base = MockLLMClient(responses=[ROUTE, ANSWER])
    advisor, built = _switching([None], {}, base)

    await advisor.ask("t1", "What does the kill switch do?")

    assert built == []
    assert [call["model"] for call in base.calls] == ["env-router", "env-model"]


async def test_a_pick_that_cannot_be_reached_falls_back_to_the_advisors_own_settings() -> None:
    base = MockLLMClient(responses=[ROUTE, ANSWER])
    advisor, _ = _switching([ModelChoice("anthropic", "claude", None)], {}, base)

    result = await advisor.ask("t1", "What does the kill switch do?")

    assert result.answer is not None
    assert [call["model"] for call in base.calls] == ["env-router", "env-model"]


async def test_a_new_pick_applies_from_the_next_question_and_the_thread_carries_on() -> None:
    first = MockLLMClient(responses=[ROUTE, ANSWER])
    second = MockLLMClient(
        responses=[{"reason": "standalone", "standalone": "And close intents?", "clarify": ""}, ROUTE, ANSWER]
    )
    advisor, built = _switching(
        [ModelChoice("codex", "a", None), ModelChoice("cli", "b", None)],
        {"codex": first, "cli": second},
        MockLLMClient(),
    )

    await advisor.ask("t1", "What does the kill switch do?")
    result = await advisor.ask("t1", "And close intents?")

    assert built == ["codex", "cli"]
    assert result.trajectory[0] == "rewrite"
    assert [call["model"] for call in second.calls] == ["b", "b", "b"]


async def test_the_same_pick_does_not_rebuild_the_advisor() -> None:
    codex = MockLLMClient(responses=[ROUTE, ANSWER, ROUTE, ANSWER])
    advisor, built = _switching([ModelChoice("codex", "a", None)], {"codex": codex}, MockLLMClient())

    await advisor.ask("t1", "What does the kill switch do?")
    await advisor.ask("t2", "What does the kill switch do?")

    assert built == ["codex"]


def test_an_unknown_codex_effort_falls_back_to_low() -> None:
    assert research_llm_settings({"LLM_RESEARCH_CODEX_REASONING_EFFORT": "turbo"}).codex_reasoning_effort == "low"
    assert research_llm_settings({"LLM_RESEARCH_CODEX_REASONING_EFFORT": "high"}).codex_reasoning_effort == "high"
