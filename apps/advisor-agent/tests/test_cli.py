"""What `advisor ask` prints: the answer, its sources, and how the graph got there."""

from __future__ import annotations

import pytest
from advisor_agent.cli import chat, main, render, services_from_env
from advisor_agent.graph import AdvisorResult
from platform_rag.answer import Answer
from platform_security import JWTSettings, decode_access_token

pytestmark = pytest.mark.unit


def test_an_answer_is_printed_with_its_citations_and_trajectory() -> None:
    answer = Answer(
        "", "It rejects new intents.", ("risk.py::kill",), ("made-up",), False, ("risk.py::kill",), ("c",), "m"
    )
    result = AdvisorResult("Q?", "corpus", answer, ("router", "retrieve", "synthesize"))

    text = render(result)

    assert text.splitlines()[0] == "It rejects new intents."
    assert "sources: risk.py::kill" in text
    assert "not retrieved, dropped: made-up" in text
    assert "route: corpus · router → retrieve → synthesize" in text


def test_an_error_is_printed_instead_of_an_answer() -> None:
    text = render(AdvisorResult("Q?", None, None, ("router",), error="ConnectError: refused"))

    assert text.startswith("error: ConnectError: refused")


def test_mint_token_prints_a_viewer_token_for_the_operator(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SECURITY_JWT_SECRET", "s" * 32)

    assert main(["mint-token", "--days", "7"]) == 0

    principal = decode_access_token(capsys.readouterr().out.strip(), settings=JWTSettings())
    assert principal.roles == ("viewer",)


def test_services_are_wired_only_when_a_token_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ADVISOR_SERVICE_TOKEN", raising=False)
    assert services_from_env() is None

    monkeypatch.setenv("ADVISOR_SERVICE_TOKEN", "tok")
    assert services_from_env() is not None


async def test_chat_sends_follow_ups_to_one_thread_and_routes_a_reply_to_a_clarifying_question() -> None:
    class ScriptedAdvisor:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str, str]] = []

        async def ask(self, thread_id: str, question: str) -> AdvisorResult:
            self.calls.append(("ask", thread_id, question))
            if question == "which one?":
                return AdvisorResult(question, None, None, ("rewrite",), clarification="Limits or state?")
            return AdvisorResult(
                question, "corpus", Answer("", f"A: {question}", (), (), False, (), (), "m"), ("router",)
            )

        async def reply(self, thread_id: str, text: str) -> AdvisorResult:
            self.calls.append(("reply", thread_id, text))
            return AdvisorResult(
                "Q", "corpus", Answer("", "A: limits", (), (), False, (), (), "m"), ("rewrite", "clarify")
            )

    advisor = ScriptedAdvisor()
    lines = iter(["first", "which one?", "limits", "", None])
    out: list[str] = []

    await chat(advisor, read=lambda prompt: next(lines), write=out.append)

    assert [(kind, text) for kind, _, text in advisor.calls] == [
        ("ask", "first"),
        ("ask", "which one?"),
        ("reply", "limits"),
    ]
    assert len({thread for _, thread, _ in advisor.calls}) == 1
    assert any("Limits or state?" in chunk for chunk in out) and any("A: limits" in chunk for chunk in out)


def test_the_service_runner_builds_the_app_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from advisor_agent import cli
    from advisor_agent.graph import Deps
    from platform_llm.base import MockLLMClient

    seen: dict[str, object] = {}

    def fake_deps(args: object, *, services: object) -> tuple[Deps, str]:
        seen["model"] = args.model
        retriever = type("R", (), {"name": "r", "search": lambda self, q, k: []})()
        return Deps(client=MockLLMClient(responses=[]), router_model="r", answer_model="a", retriever=retriever), "x"

    monkeypatch.setattr(cli, "build_deps", fake_deps)
    monkeypatch.setenv("ADVISOR_MODEL", "qwen2.5:7b")
    monkeypatch.setenv("SECURITY_JWT_SECRET", "s" * 32)

    app = cli.build_app_from_env()

    assert seen["model"] == "qwen2.5:7b"
    assert "/api/v1/advisor/ask" in {getattr(r, "path", "") for r in app.routes}


def test_the_service_follows_the_pick_from_settings_when_the_research_service_is_known(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from advisor_agent import api, cli

    seen: dict[str, object] = {}
    monkeypatch.setattr(cli, "build_deps", lambda args, *, services: (object(), "x"))
    monkeypatch.setattr(cli, "Advisor", lambda deps: ("fixed", deps))
    monkeypatch.setattr(cli, "SwitchingAdvisor", lambda deps, choice: ("switching", choice))
    monkeypatch.setattr(api, "build_app", lambda advisor, **kwargs: seen.setdefault("advisor", advisor))
    monkeypatch.setenv("SERVICE_URL_LLM_RESEARCH", "http://localhost:18020")

    cli.build_app_from_env()

    kind, choice = seen["advisor"]  # type: ignore[misc]
    assert kind == "switching"
    assert choice._url == "http://localhost:18020/control/tasks/advisor"


def test_without_the_research_service_the_service_keeps_its_own_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from advisor_agent import api, cli

    deps = object()
    seen: dict[str, object] = {}
    monkeypatch.setattr(cli, "build_deps", lambda args, *, services: (deps, "x"))
    monkeypatch.setattr(cli, "Advisor", lambda d: ("fixed", d))
    monkeypatch.setattr(api, "build_app", lambda advisor, **kwargs: seen.setdefault("advisor", advisor))
    monkeypatch.delenv("SERVICE_URL_LLM_RESEARCH", raising=False)

    cli.build_app_from_env()

    assert seen["advisor"] == ("fixed", deps)
