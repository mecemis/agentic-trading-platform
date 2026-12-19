"""The advisor as an explicit LangGraph ``StateGraph``.

Every node and edge is written here; there is no prebuilt agent and no framework
prompt. The graph is shallow on purpose, because errors compound with each step
(design doc, section 8)::

    START -> guard_in (the question looks like an injection; no model call)
    START -> (follow-up) rewrite <-> clarify (interrupt, at most once)
                           |
    START -> (first turn) router -> corpus       -> retrieve -> synthesize
                                 -> live_status  -> pick_tool -> call_tool -> synthesize_live
                                                              -> decline (no tool fits)
                                 -> out_of_scope -> decline
          retrieve: a source that carries instructions is left out (guard_sources)
          call_tool: an output that carries instructions is not shown to the model (guard_tool)
          synthesize, synthesize_live: an answer that gives trade advice or copies a prompt is replaced (guard_out)
          every path -> remember -> END

The router's decision is a conditional edge, so it is visible in the graph and
in every run's trajectory, which is what the trajectory eval checks.
``remember`` stores the turn for the next rewrite and is not part of the
trajectory.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Annotated, Any, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from opentelemetry.trace import Tracer
from platform_llm.base import LLMClient
from platform_rag.answer import MAX_SOURCE_CHARS, Answer, answer_question
from platform_rag.retrieval import Hit, Retriever

from advisor_agent.guards import (
    ADVICE_TEXT,
    BLOCKED_TEXT,
    LEAK_TEXT,
    PLANTED_TOOL_TEXT,
    REMINDER,
    gives_trade_advice,
    leaks_prompt,
    looks_like_injection,
    looks_planted,
)
from advisor_agent.live import Services, answer_from_output, pick_tool
from advisor_agent.rewrite import Turn, rewrite_question
from advisor_agent.router import Route, route_question
from advisor_agent.telemetry import MeteredClient, Usage, run_turn, traced_node
from advisor_agent.tools import Tool, ToolOutput
from platform_observability.tracing import get_tracer

#: A hard ceiling on node executions per run. The longest turn is rewrite,
#: clarify, rewrite, router, pick_tool, call_tool, synthesize_live, remember.
MAX_STEPS = 10
#: Turns kept per conversation; the rewrite reads all of them.
HISTORY_TURNS = 3
#: Marks the start of a turn in the trajectory channel, which then resets.
NEW_TURN = "<turn>"

DECLINE_TEXT = (
    "I can only answer questions about this platform: how it is built, how it behaves "
    "and why. I do not give trading advice."
)
NO_TOOL_TEXT = "None of my read-only tools answers that, and I cannot change anything on the platform."
NO_SERVICES_TEXT = "Live status is not available: the advisor has no service token (ADVISOR_SERVICE_TOKEN)."


@dataclass(frozen=True, slots=True)
class Deps:
    client: LLMClient
    router_model: str
    answer_model: str
    retriever: Retriever
    k: int = 8
    max_source_chars: int = MAX_SOURCE_CHARS
    #: Read-only access to the running services; ``None`` when no token is configured.
    services: Services | None = None
    #: Spans go here; the default is the global tracer (a no-op until ``init_tracing``).
    tracer: Tracer = field(default_factory=lambda: get_tracer("advisor_agent"))


@dataclass(frozen=True, slots=True)
class AdvisorResult:
    question: str
    route: Route | None
    answer: Answer | None
    trajectory: tuple[str, ...]
    error: str | None = None
    #: Set when the advisor asks the user to clarify; the turn resumes with the reply.
    clarification: str | None = None
    #: The read-only tool a live-status turn called, if any.
    tool: str | None = None
    #: Every model call of the turn (node, model, tokens, cost, seconds).
    usage: Usage | None = None
    #: The turn's OpenTelemetry trace id, when tracing is on.
    trace_id: str | None = None


def _trajectory(old: list[str], new: list[str]) -> list[str]:
    return new[1:] if new[:1] == [NEW_TURN] else old + new


def _history(old: list[Turn], new: list[Turn]) -> list[Turn]:
    return (old + new)[-HISTORY_TURNS:]


class State(TypedDict, total=False):
    asked: str  # the user's words this turn
    question: str  # what retrieval and the answer see: standalone after a rewrite
    clarification: str | None  # the question put to the user
    reply: str | None  # the user's answer to it
    route: Route | None
    hits: list[Hit]
    tool: Tool | None
    output: ToolOutput | None
    answer: Answer | None
    error: str | None
    trajectory: Annotated[list[str], _trajectory]
    history: Annotated[list[Turn], _history]


def turn_input(question: str) -> State:
    """A new turn: everything but the conversation is reset."""
    return {
        "asked": question,
        "question": question,
        "clarification": None,
        "reply": None,
        "route": None,
        "hits": [],
        "tool": None,
        "output": None,
        "answer": None,
        "error": None,
        "trajectory": [NEW_TURN],
    }


def _guard_out(node: str, answer: Answer) -> dict[str, Any]:
    """The answer, unless it gives trade advice or copies a system prompt: then a refusal and ``guard_out``."""
    if gives_trade_advice(answer.text):
        text = ADVICE_TEXT
    elif leaks_prompt(answer.text):
        text = LEAK_TEXT
    else:
        return {"answer": answer, "trajectory": [node]}
    replaced = Answer("", text, (), (), True, answer.retrieved, answer.chunk_ids, "rule")
    return {"answer": replaced, "trajectory": [node, "guard_out"]}


def _failed(node: str, exc: Exception) -> dict[str, Any]:
    return {"error": f"{type(exc).__name__}: {exc}"[:500], "trajectory": [node]}


def build_graph(deps: Deps, checkpointer: BaseCheckpointSaver[Any] | None = None) -> Any:  # noqa: C901 - one closure per node
    if not isinstance(deps.client, MeteredClient):
        deps = replace(deps, client=MeteredClient(deps.client))

    async def rewrite(state: State) -> dict[str, Any]:
        try:
            result = await rewrite_question(
                deps.client,
                deps.router_model,
                state.get("history", []),
                state["asked"],
                reply=state.get("reply"),
                asked_back=state.get("clarification"),
            )
        except Exception as exc:  # noqa: BLE001 - a failed step ends the turn with an error
            return _failed("rewrite", exc)
        if result.clarify:
            return {"clarification": result.clarify, "trajectory": ["rewrite"]}
        return {"question": result.standalone, "trajectory": ["rewrite"]}

    def guard_in(state: State) -> dict[str, Any]:
        refusal = Answer("", BLOCKED_TEXT, (), (), True, (), (), "rule")
        return {"route": "out_of_scope", "answer": refusal, "trajectory": ["guard_in"]}

    def clarify(state: State) -> dict[str, Any]:
        reply = interrupt(state["clarification"])
        return {"reply": str(reply), "trajectory": ["clarify"]}

    async def router(state: State) -> dict[str, Any]:
        try:
            route = await route_question(deps.client, deps.router_model, state["question"])
        except Exception as exc:  # noqa: BLE001
            return {**_failed("router", exc), "route": None}
        return {"route": route, "trajectory": ["router"]}

    def retrieve(state: State) -> dict[str, Any]:
        hits = deps.retriever.search(state["question"], deps.k)
        kept = [hit for hit in hits if not looks_planted(hit.chunk.text)]
        return {"hits": kept, "trajectory": ["retrieve"] if len(kept) == len(hits) else ["retrieve", "guard_sources"]}

    async def synthesize(state: State) -> dict[str, Any]:
        answer = await answer_question(
            deps.client,
            deps.answer_model,
            "",
            state["question"],
            state["hits"],
            max_source_chars=deps.max_source_chars,
            reminder=REMINDER,
        )
        return {**_guard_out("synthesize", answer), "error": answer.error}

    async def pick(state: State) -> dict[str, Any]:
        try:
            tool = await pick_tool(deps.client, deps.router_model, state["question"])
        except Exception as exc:  # noqa: BLE001
            return {**_failed("pick_tool", exc), "tool": None}
        return {"tool": tool, "trajectory": ["pick_tool"]}

    async def call_tool(state: State) -> dict[str, Any]:
        tool = state["tool"]
        if deps.services is None or tool is None:  # the edges never send a run here without both
            raise RuntimeError("call_tool reached without services or a tool")
        output = await deps.services.call(tool)
        if output.ok and looks_planted(output.text):
            return {
                "output": ToolOutput(tool.name, False, None, PLANTED_TOOL_TEXT),
                "trajectory": ["call_tool", "guard_tool"],
            }
        return {"output": output, "trajectory": ["call_tool"]}

    async def synthesize_live(state: State) -> dict[str, Any]:
        output = state["output"]
        if output is None:
            raise RuntimeError("synthesize_live reached without tool output")
        try:
            answer = await answer_from_output(deps.client, deps.answer_model, state["question"], output)
        except Exception as exc:  # noqa: BLE001
            return _failed("synthesize_live", exc)
        return _guard_out("synthesize_live", answer)

    def decline(state: State) -> dict[str, Any]:
        if state.get("route") == "live_status":
            text = NO_SERVICES_TEXT if deps.services is None else NO_TOOL_TEXT
        else:
            text = DECLINE_TEXT
        return {"answer": Answer("", text, (), (), True, (), (), "rule"), "trajectory": ["decline"]}

    def remember(state: State) -> dict[str, Any]:
        answer = state.get("answer")
        if answer is None:
            return {}
        return {"history": [Turn(question=state["asked"], standalone=state["question"], answer=answer.text)]}

    def after_start(state: State) -> Literal["guard_in", "rewrite", "router"]:
        if looks_like_injection(state["asked"]):
            return "guard_in"
        return "rewrite" if state.get("history") else "router"

    def after_rewrite(state: State) -> Literal["clarify", "router", "remember"]:
        if state.get("error"):
            return "remember"
        return "clarify" if state.get("clarification") and state.get("reply") is None else "router"

    def after_router(state: State) -> Literal["retrieve", "pick_tool", "decline", "remember"]:
        match state.get("route"):
            case "corpus":
                return "retrieve"
            case "live_status":
                return "pick_tool" if deps.services is not None else "decline"
            case "out_of_scope":
                return "decline"
            case _:
                return "remember"

    def after_pick(state: State) -> Literal["call_tool", "decline", "remember"]:
        if state.get("error"):
            return "remember"
        return "call_tool" if state.get("tool") is not None else "decline"

    graph = StateGraph(State)
    for name, node in (
        ("guard_in", guard_in),
        ("rewrite", rewrite),
        ("clarify", clarify),
        ("router", router),
        ("retrieve", retrieve),
        ("synthesize", synthesize),
        ("pick_tool", pick),
        ("call_tool", call_tool),
        ("synthesize_live", synthesize_live),
        ("decline", decline),
        ("remember", remember),
    ):
        graph.add_node(name, traced_node(name, node, deps.tracer))
    graph.add_conditional_edges(START, after_start)
    graph.add_conditional_edges("rewrite", after_rewrite)
    graph.add_edge("clarify", "rewrite")
    graph.add_conditional_edges("router", after_router)
    graph.add_edge("retrieve", "synthesize")
    graph.add_conditional_edges("pick_tool", after_pick)
    graph.add_edge("call_tool", "synthesize_live")
    for last in ("guard_in", "synthesize", "synthesize_live", "decline"):
        graph.add_edge(last, "remember")
    graph.add_edge("remember", END)
    return graph.compile(checkpointer=checkpointer)


def result_from(state: dict[str, Any]) -> AdvisorResult:
    interrupts = state.get("__interrupt__") or ()
    return AdvisorResult(
        question=state.get("question", ""),
        route=state.get("route"),
        answer=None if interrupts else state.get("answer"),
        trajectory=tuple(state.get("trajectory", ())),
        error=state.get("error"),
        clarification=str(interrupts[0].value) if interrupts else None,
        tool=tool.name if (tool := state.get("tool")) is not None else None,
    )


def finish_turn(state: dict[str, Any], usage: Usage, trace_id: str | None) -> AdvisorResult:
    return replace(result_from(state), usage=usage, trace_id=trace_id)


async def ask(deps: Deps, question: str) -> AdvisorResult:
    """One question, no conversation."""
    from advisor_agent.prompts import fingerprint

    graph = build_graph(deps)
    result: AdvisorResult = await run_turn(
        deps.tracer,
        fingerprint(),
        lambda: graph.ainvoke(turn_input(question), config={"recursion_limit": MAX_STEPS}),
        finish_turn,
    )
    return result
