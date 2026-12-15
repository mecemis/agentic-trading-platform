"""The advisor as an explicit LangGraph ``StateGraph``.

Every node and edge is written here; there is no prebuilt agent and no framework
prompt. The graph is shallow on purpose, because errors compound with each step
(design doc, section 8)::

    START -> router -> corpus       -> retrieve -> synthesize -> END
                    -> out_of_scope -> decline                 -> END
                    -> (router failed)                         -> END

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

from advisor_agent.router import Route, route_question

#: A hard ceiling on node executions per question. The longest path today is
#: three nodes; the budget leaves room for the tool and rewrite nodes to come.
MAX_STEPS = 8

DECLINE_TEXT = (
    "I can only answer questions about this platform: how it is built, how it behaves "
    "and why. I do not give trading advice."
)


@dataclass(frozen=True, slots=True)
class Deps:
    client: LLMClient
    router_model: str
    answer_model: str
    retriever: Retriever
    k: int = 8
    max_source_chars: int = MAX_SOURCE_CHARS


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

    def decline(state: State) -> dict[str, Any]:
        answer = Answer("", DECLINE_TEXT, (), (), True, (), (), "rule")
        return {"answer": answer, "trajectory": ["decline"]}

    def after_router(state: State) -> Literal["retrieve", "decline", "__end__"]:
        match state.get("route"):
            case "corpus":
                return "retrieve"
            case "out_of_scope":
                return "decline"
            case _:
                return "__end__"

    graph = StateGraph(State)
    graph.add_node("router", router)
    graph.add_node("retrieve", retrieve)
    graph.add_node("synthesize", synthesize)
    graph.add_node("decline", decline)
    graph.add_edge(START, "router")
    graph.add_conditional_edges("router", after_router)
    graph.add_edge("retrieve", "synthesize")
    graph.add_edge("synthesize", END)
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
