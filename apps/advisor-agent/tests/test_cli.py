"""What `advisor ask` prints: the answer, its sources, and how the graph got there."""

from __future__ import annotations

import pytest
from advisor_agent.cli import main, render, services_from_env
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
