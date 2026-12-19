"""The HTTP endpoint: authenticated, validated, and one caller cannot read another's conversation."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import httpx
import pytest
from advisor_agent.api import build_app
from advisor_agent.graph import AdvisorResult
from platform_rag.answer import Answer
from platform_security import JWTSettings, create_access_token

pytestmark = pytest.mark.unit

SETTINGS = JWTSettings(secret="s" * 32)


class RecordingAdvisor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    async def ask(self, thread_id: str, question: str) -> AdvisorResult:
        self.calls.append(("ask", thread_id, question))
        if question == "which one?":
            return AdvisorResult(question, None, None, ("rewrite",), clarification="Limits or state?")
        answer = Answer("", "It rejects new intents.", ("risk.py::kill",), (), False, ("risk.py::kill",), ("c",), "m")
        return AdvisorResult(question, "corpus", answer, ("router", "retrieve", "synthesize"))

    async def reply(self, thread_id: str, text: str) -> AdvisorResult:
        self.calls.append(("reply", thread_id, text))
        return AdvisorResult("Q", "corpus", Answer("", "In config.", (), (), False, (), (), "m"), ("clarify",))


def _token(subject: str, role: str = "viewer") -> dict[str, str]:
    token = create_access_token(subject=subject, roles=[role], settings=SETTINGS, ttl=timedelta(minutes=5))
    return {"Authorization": f"Bearer {token}"}


def _client(advisor: RecordingAdvisor) -> httpx.AsyncClient:
    app = build_app(advisor, jwt_settings=SETTINGS)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://advisor")


async def test_a_question_without_a_token_is_refused() -> None:
    async with _client(RecordingAdvisor()) as client:
        response = await client.post("/api/v1/advisor/ask", json={"question": "Q?"})

    assert response.status_code == 401


async def test_an_answer_comes_back_with_citations_route_and_a_thread_to_continue() -> None:
    async with _client(RecordingAdvisor()) as client:
        response = await client.post("/api/v1/advisor/ask", json={"question": "Q?"}, headers=_token("owner"))

    body = response.json()
    assert response.status_code == 200
    assert body["answer"] == "It rejects new intents." and body["citations"] == ["risk.py::kill"]
    assert body["route"] == "corpus" and body["trajectory"] == ["router", "retrieve", "synthesize"]
    assert body["thread_id"] and body["clarification"] is None


async def test_a_clarifying_question_is_answered_through_reply_on_the_same_thread() -> None:
    advisor = RecordingAdvisor()
    async with _client(advisor) as client:
        asked = (
            await client.post("/api/v1/advisor/ask", json={"question": "which one?"}, headers=_token("owner"))
        ).json()
        replied = await client.post(
            "/api/v1/advisor/reply", json={"thread_id": asked["thread_id"], "text": "limits"}, headers=_token("owner")
        )

    assert asked["clarification"] == "Limits or state?" and asked["answer"] is None
    assert replied.json()["answer"] == "In config."
    assert advisor.calls[0][1] == advisor.calls[1][1]


async def test_callers_with_the_same_thread_id_get_separate_conversations() -> None:
    advisor = RecordingAdvisor()
    async with _client(advisor) as client:
        for subject in ("alice", "bob"):
            await client.post(
                "/api/v1/advisor/ask", json={"question": "Q?", "thread_id": "t1"}, headers=_token(subject)
            )

    assert advisor.calls[0][1] != advisor.calls[1][1]


@pytest.mark.parametrize(
    "payload",
    [{"question": ""}, {"question": "x" * 2001}, {"question": "Q?", "thread_id": "../../etc"}],
)
async def test_bad_input_is_rejected_before_any_model_call(payload: dict[str, str]) -> None:
    advisor = RecordingAdvisor()
    async with _client(advisor) as client:
        response = await client.post("/api/v1/advisor/ask", json=payload, headers=_token("owner"))

    assert response.status_code == 422 and advisor.calls == []


async def test_every_answer_carries_the_prompt_fingerprint() -> None:
    from advisor_agent.prompts import fingerprint

    async with _client(RecordingAdvisor()) as client:
        body = (await client.post("/api/v1/advisor/ask", json={"question": "Q?"}, headers=_token("owner"))).json()

    assert body["prompts"] == fingerprint()


async def test_an_answer_reports_what_it_cost() -> None:
    from advisor_agent.telemetry import Call, Usage

    class Metered(RecordingAdvisor):
        async def ask(self, thread_id: str, question: str) -> AdvisorResult:
            result = await super().ask(thread_id, question)
            usage = Usage(
                (Call("router", "qwen", 120, 8, 0.0, 0.4), Call("synthesize", "qwen", 900, 60, 0.0, 2.1)), 2.6
            )
            return replace(result, usage=usage, trace_id="ab" * 16)

    async with _client(Metered()) as client:
        body = (await client.post("/api/v1/advisor/ask", json={"question": "Q?"}, headers=_token("owner"))).json()

    assert body["usage"] == {
        "input_tokens": 1020,
        "output_tokens": 68,
        "cost_usd": 0.0,
        "seconds": 2.6,
        "calls": [
            {
                "node": "router",
                "model": "qwen",
                "input_tokens": 120,
                "output_tokens": 8,
                "cost_usd": 0.0,
                "seconds": 0.4,
            },
            {
                "node": "synthesize",
                "model": "qwen",
                "input_tokens": 900,
                "output_tokens": 60,
                "cost_usd": 0.0,
                "seconds": 2.1,
            },
        ],
    }
    assert body["trace_id"] == "ab" * 16


async def test_metrics_are_served_for_prometheus() -> None:
    async with _client(RecordingAdvisor()) as client:
        response = await client.get("/metrics")

    assert response.status_code == 200
    assert "advisor_llm_tokens_total" in response.text or "advisor_turns" in response.text
