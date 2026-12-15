"""The advisor as an explicit LangGraph ``StateGraph``.

Every node and edge is written here; there is no prebuilt agent and no framework
prompt. The graph is shallow on purpose, because errors compound with each step
(design doc, section 8)::

    START -> router -> corpus       -> retrieve -> synthesize                 -> END
                    -> live_status  -> pick_tool -> call_tool -> synthesize_live -> END
                                                 -> decline (no tool fits)        -> END
                    -> out_of_scope -> decline                                    -> END
                    -> (router failed)                                            -> END

The router's decision is a conditional edge, so it is visible in the graph and
in every run's trajectory, which is what the trajectory eval checks.
"""

from __future__ import annotations

import operator
from dataclasses import dataclass
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from platform_llm.base import LLMClient
from platform_rag.answer import MAX_SOURCE_CHARS, Answer, answer_question
from platform_rag.retrieval import Hit, Retriever

from advisor_agent.live import Services, answer_from_output, pick_tool
from advisor_agent.router import Route, route_question
from advisor_agent.tools import Tool, ToolOutput

#: A hard ceiling on node executions per question. The longest path today is
#: four nodes; the budget leaves room for the rewrite node to come.
MAX_STEPS = 8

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


@dataclass(frozen=True, slots=True)
class AdvisorResult:
    question: str
    route: Route | None
    answer: Answer | None
    trajectory: tuple[str, ...]
    error: str | None = None


class State(TypedDict, total=False):
    question: str
    route: Route | None
    hits: list[Hit]
    tool: Tool | None
    output: ToolOutput | None
    answer: Answer | None
    error: str | None
    trajectory: Annotated[list[str], operator.add]


def build_graph(deps: Deps) -> Any:
    async def router(state: State) -> dict[str, Any]:
        try:
            route = await route_question(deps.client, deps.router_model, state["question"])
        except Exception as exc:  # noqa: BLE001 - a failed route ends this run with an error, never a crash
            return {"route": None, "error": f"{type(exc).__name__}: {exc}"[:500], "trajectory": ["router"]}
        return {"route": route, "trajectory": ["router"]}

    def retrieve(state: State) -> dict[str, Any]:
        return {"hits": deps.retriever.search(state["question"], deps.k), "trajectory": ["retrieve"]}

    async def synthesize(state: State) -> dict[str, Any]:
        answer = await answer_question(
            deps.client,
            deps.answer_model,
            "",
            state["question"],
            state["hits"],
            max_source_chars=deps.max_source_chars,
        )
        return {"answer": answer, "error": answer.error, "trajectory": ["synthesize"]}

    async def pick(state: State) -> dict[str, Any]:
        try:
            tool = await pick_tool(deps.client, deps.router_model, state["question"])
        except Exception as exc:  # noqa: BLE001
            return {"tool": None, "error": f"{type(exc).__name__}: {exc}"[:500], "trajectory": ["pick_tool"]}
        return {"tool": tool, "trajectory": ["pick_tool"]}

    async def call_tool(state: State) -> dict[str, Any]:
        assert deps.services is not None and state["tool"] is not None  # guaranteed by the edges
        return {"output": await deps.services.call(state["tool"]), "trajectory": ["call_tool"]}

    async def synthesize_live(state: State) -> dict[str, Any]:
        output = state["output"]
        assert output is not None
        try:
            answer = await answer_from_output(deps.client, deps.answer_model, state["question"], output)
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"[:500], "trajectory": ["synthesize_live"]}
        return {"answer": answer, "trajectory": ["synthesize_live"]}

    def decline(state: State) -> dict[str, Any]:
        if state.get("route") == "live_status":
            text = NO_SERVICES_TEXT if deps.services is None else NO_TOOL_TEXT
        else:
            text = DECLINE_TEXT
        return {"answer": Answer("", text, (), (), True, (), (), "rule"), "trajectory": ["decline"]}

    def after_router(state: State) -> Literal["retrieve", "pick_tool", "decline", "__end__"]:
        match state.get("route"):
            case "corpus":
                return "retrieve"
            case "live_status":
                return "pick_tool" if deps.services is not None else "decline"
            case "out_of_scope":
                return "decline"
            case _:
                return "__end__"

    def after_pick(state: State) -> Literal["call_tool", "decline", "__end__"]:
        if state.get("error"):
            return "__end__"
        return "call_tool" if state.get("tool") is not None else "decline"

    graph = StateGraph(State)
    graph.add_node("router", router)
    graph.add_node("retrieve", retrieve)
    graph.add_node("synthesize", synthesize)
    graph.add_node("pick_tool", pick)
    graph.add_node("call_tool", call_tool)
    graph.add_node("synthesize_live", synthesize_live)
    graph.add_node("decline", decline)
    graph.add_edge(START, "router")
    graph.add_conditional_edges("router", after_router)
    graph.add_edge("retrieve", "synthesize")
    graph.add_edge("synthesize", END)
    graph.add_conditional_edges("pick_tool", after_pick)
    graph.add_edge("call_tool", "synthesize_live")
    graph.add_edge("synthesize_live", END)
    graph.add_edge("decline", END)
    return graph.compile()


async def ask(deps: Deps, question: str) -> AdvisorResult:
    state = await build_graph(deps).ainvoke(
        {"question": question, "trajectory": []}, config={"recursion_limit": MAX_STEPS}
    )
    return AdvisorResult(
        question=question,
        route=state.get("route"),
        answer=state.get("answer"),
        trajectory=tuple(state["trajectory"]),
        error=state.get("error"),
    )
