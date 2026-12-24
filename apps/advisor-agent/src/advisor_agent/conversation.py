"""Conversations: the advisor graph with a checkpointer, one thread per conversation.

The checkpointer keeps each thread's state between turns, so a follow-up is
rewritten from what was said before, and a turn paused on a clarifying
question resumes where it stopped. Checkpoints are deserialized only into the
advisor's own types: LangGraph's default accepts any type with a warning,
which lets whoever can write a checkpoint choose what gets constructed.
A checkpoint round trip turns tuples into lists, so only per-turn values a node
built in this run are handed out, never values read back from a checkpoint.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any, Protocol

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command
from platform_llm.base import LLMClient
from platform_rag.answer import Answer
from platform_rag.chunking import Chunk
from platform_rag.documents import SourceKind
from platform_rag.retrieval import Hit

from advisor_agent.graph import HISTORY_TURNS, MAX_STEPS, AdvisorResult, Deps, build_graph, finish_turn, turn_input
from advisor_agent.model_choice import ModelChoice, client_for
from advisor_agent.telemetry import run_turn
from advisor_agent.tools import Tool, ToolOutput
from platform_observability import get_logger

__all__ = ["HISTORY_TURNS", "Advisor", "Conversation", "SwitchingAdvisor", "checkpoint_serde"]

logger = get_logger(__name__)

CHECKPOINT_TYPES: tuple[type, ...] = (Answer, Chunk, Hit, SourceKind, Tool, ToolOutput)


class Conversation(Protocol):
    """What the CLI and the HTTP endpoint need from the advisor."""

    async def ask(self, thread_id: str, question: str) -> AdvisorResult: ...
    async def reply(self, thread_id: str, text: str) -> AdvisorResult: ...


def checkpoint_serde() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)


class Advisor:
    def __init__(self, deps: Deps, checkpointer: Any | None = None) -> None:
        self._tracer = deps.tracer
        self._graph = build_graph(deps, checkpointer or InMemorySaver(serde=checkpoint_serde()))

    async def ask(self, thread_id: str, question: str) -> AdvisorResult:
        return await self._run(turn_input(question), thread_id)

    async def reply(self, thread_id: str, text: str) -> AdvisorResult:
        """Answer the clarifying question the advisor asked; the paused turn continues."""
        return await self._run(Command(resume=text), thread_id)

    async def _run(self, payload: Any, thread_id: str) -> AdvisorResult:
        from advisor_agent.prompts import fingerprint

        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": MAX_STEPS}
        result: AdvisorResult = await run_turn(
            self._tracer, fingerprint(), lambda: self._graph.ainvoke(payload, config=config), finish_turn
        )
        return result


class ChoiceSource(Protocol):
    async def get(self) -> ModelChoice | None: ...


class SwitchingAdvisor:
    """The advisor on whatever source and model Settings picks for it, checked per question.

    One checkpointer is shared by every graph it builds, so a thread carries
    on across a switch. With no pick (the research service is unreachable),
    or a pick this process cannot reach, it runs on ``deps`` as started.
    """

    def __init__(
        self,
        deps: Deps,
        choice: ChoiceSource,
        *,
        build_client: Callable[[ModelChoice], LLMClient] = client_for,
        checkpointer: Any | None = None,
    ) -> None:
        self._base = deps
        self._choice = choice
        self._build_client = build_client
        self._checkpointer = checkpointer or InMemorySaver(serde=checkpoint_serde())
        self._key: tuple[str, str] | None = None
        self._advisor = Advisor(deps, self._checkpointer)

    async def ask(self, thread_id: str, question: str) -> AdvisorResult:
        return await (await self._current()).ask(thread_id, question)

    async def reply(self, thread_id: str, text: str) -> AdvisorResult:
        return await (await self._current()).reply(thread_id, text)

    async def _current(self) -> Advisor:
        choice = await self._choice.get()
        key = (choice.backend, choice.model) if choice is not None else None
        if key == self._key:
            return self._advisor
        self._key = key
        self._advisor = Advisor(self._deps_for(choice), self._checkpointer)
        return self._advisor

    def _deps_for(self, choice: ModelChoice | None) -> Deps:
        if choice is None:
            return self._base
        try:
            client = self._build_client(choice)
        except ValueError as exc:
            logger.warning("advisor_model_choice_unreachable", backend=choice.backend, error=str(exc))
            return self._base
        logger.info("advisor_model_switched", backend=choice.backend, model=choice.model)
        return replace(self._base, client=client, router_model=choice.model, answer_model=choice.model)
