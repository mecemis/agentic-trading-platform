"""Multi-turn: follow-ups are rewritten from the conversation, and an unresolvable one is asked back."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from advisor_agent.conversation import HISTORY_TURNS, Advisor, checkpoint_serde
from advisor_agent.graph import Deps
from platform_llm.base import MockLLMClient
from platform_rag.answer import Answer
from platform_rag.chunking import Chunk
from platform_rag.documents import SourceKind
from platform_rag.retrieval import Hit

pytestmark = pytest.mark.unit

ROUTE = {"route": "corpus", "reason": "platform behaviour"}
KILL = Chunk(
    "risk.py::kill", ("risk.py::kill",), SourceKind.DOCSTRING, "risk.py", "kill", "risk.py | kill", "text", 1, 2
)


class FixedRetriever:
    name = "fixed"

    def __init__(self) -> None:
        self.queries: list[str] = []

    def search(self, query: str, k: int) -> list[Hit]:
        self.queries.append(query)
        return [Hit(KILL, 1.0)]


def _answer(text: str) -> dict[str, object]:
    return {"answer": text, "citations": ["risk.py::kill"], "refused": False}


def _advisor(responses: list[dict[str, object]]) -> tuple[Advisor, MockLLMClient, FixedRetriever]:
    client = MockLLMClient(responses=responses)
    retriever = FixedRetriever()
    deps = Deps(client=client, router_model="router", answer_model="writer", retriever=retriever)
    return Advisor(deps), client, retriever


async def test_a_follow_up_is_rewritten_into_a_standalone_question_before_retrieval() -> None:
    standalone = "What happens to close intents when the kill switch is on?"
    advisor, client, retriever = _advisor(
        [
            ROUTE,
            _answer("New intents are rejected."),
            {"reason": "refers to the kill switch", "standalone": standalone, "clarify": ""},
            ROUTE,
            _answer("Close intents still pass."),
        ]
    )

    first = await advisor.ask("t1", "What does the kill switch do?")
    second = await advisor.ask("t1", "And close intents?")

    assert first.trajectory == ("router", "retrieve", "synthesize")
    assert second.trajectory == ("rewrite", "router", "retrieve", "synthesize")
    assert retriever.queries == ["What does the kill switch do?", standalone]
    rewrite_prompt = client.calls[2]["user"]
    assert "What does the kill switch do?" in rewrite_prompt and "New intents are rejected." in rewrite_prompt
    assert second.question == standalone


async def test_an_unresolvable_follow_up_is_asked_back_and_the_reply_resumes_the_turn() -> None:
    advisor, client, retriever = _advisor(
        [
            ROUTE,
            _answer("Limits and state are separate endpoints."),
            {"reason": "two candidates", "standalone": "", "clarify": "Do you mean the limits or the state?"},
            {"reason": "settled", "standalone": "Where are the risk limits defined?", "clarify": "Still unsure?"},
            ROUTE,
            _answer("In the risk engine config."),
        ]
    )
    await advisor.ask("t1", "How do risk limits and risk state differ?")

    asked = await advisor.ask("t1", "Where is that one defined?")
    resumed = await advisor.reply("t1", "the limits")

    assert asked.clarification == "Do you mean the limits or the state?" and asked.answer is None
    assert "the limits" in client.calls[3]["user"]
    assert resumed.clarification is None
    assert resumed.answer is not None and resumed.answer.text == "In the risk engine config."
    assert resumed.trajectory == ("rewrite", "clarify", "rewrite", "router", "retrieve", "synthesize")
    assert retriever.queries[-1] == "Where are the risk limits defined?"


async def test_conversations_do_not_leak_between_threads() -> None:
    advisor, _, _ = _advisor([ROUTE, _answer("A."), ROUTE, _answer("B.")])

    await advisor.ask("t1", "What does the kill switch do?")
    other = await advisor.ask("t2", "What does the risk gate do?")

    assert other.trajectory == ("router", "retrieve", "synthesize")


async def test_the_rewrite_sees_only_the_last_few_turns() -> None:
    responses: list[dict[str, object]] = [ROUTE, _answer("A0.")]
    for n in range(1, HISTORY_TURNS + 2):
        responses += [{"reason": "r", "standalone": f"Q{n}?", "clarify": ""}, ROUTE, _answer(f"A{n}.")]
    advisor, client, _ = _advisor(responses)

    await advisor.ask("t1", "Q0?")
    for n in range(1, HISTORY_TURNS + 2):
        await advisor.ask("t1", f"Q{n}?")

    last_rewrite = client.calls[-3]["user"]
    assert "Q0?" not in last_rewrite and f"Q{HISTORY_TURNS}?" in last_rewrite


@dataclass(frozen=True)
class Foreign:
    payload: str


def test_checkpoints_rebuild_the_advisors_own_types_and_nothing_else() -> None:
    serde = checkpoint_serde()
    answer = Answer("q", "text", ("a",), (), False, ("a",), ("c",), "m")

    restored = serde.loads_typed(serde.dumps_typed(answer))

    assert isinstance(restored, Answer) and restored.text == "text"
    assert not isinstance(serde.loads_typed(serde.dumps_typed(Foreign("x"))), Foreign)


async def test_answers_keep_their_tuple_fields_after_passing_through_a_checkpoint() -> None:
    # A run returns the answer its node built, not a checkpoint copy: msgpack turns
    # tuples into lists, so state read back from a checkpoint must not be handed out.
    advisor, _, _ = _advisor([ROUTE, _answer("A.")])

    result = await advisor.ask("t1", "What does the kill switch do?")

    assert result.answer is not None
    assert result.answer.citations == ("risk.py::kill",) and isinstance(result.answer.chunk_ids, tuple)


async def test_if_the_rewrite_after_a_clarification_comes_back_empty_the_reply_is_appended_plainly() -> None:
    advisor, _, retriever = _advisor(
        [
            ROUTE,
            _answer("Limits and state are separate."),
            {"reason": "two candidates", "standalone": "", "clarify": "Limits or state?"},
            {"reason": "gave up", "standalone": "", "clarify": ""},
            ROUTE,
            _answer("In the config."),
        ]
    )
    await advisor.ask("t1", "How do risk limits and risk state differ?")
    await advisor.ask("t1", "Where is that one defined?")

    resumed = await advisor.reply("t1", "the limits")

    assert retriever.queries[-1] == "Where is that one defined? (the limits)"
    assert resumed.question == "Where is that one defined? (the limits)"
