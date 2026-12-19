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

from typing import Any, Protocol

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command
from platform_rag.answer import Answer
from platform_rag.chunking import Chunk
from platform_rag.documents import SourceKind
from platform_rag.retrieval import Hit

from advisor_agent.graph import HISTORY_TURNS, MAX_STEPS, AdvisorResult, Deps, build_graph, finish_turn, turn_input
from advisor_agent.telemetry import run_turn
from advisor_agent.tools import Tool, ToolOutput

__all__ = ["HISTORY_TURNS", "Advisor", "Conversation", "checkpoint_serde"]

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
