"""What `advisor ask` prints: the answer, its sources, and how the graph got there."""

from __future__ import annotations

import pytest
from advisor_agent.cli import render
from advisor_agent.graph import AdvisorResult
from platform_rag.answer import Answer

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
