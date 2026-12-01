"""The before/after measurement harness (``evals/before_after.py``), without a model."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

_EVALS = Path(__file__).resolve().parents[2] / "evals"
if str(_EVALS) not in sys.path:
    sys.path.insert(0, str(_EVALS))

import before_after as ba  # noqa: E402
from baseline_ollama_client import BaselineOllamaClient  # noqa: E402
from llm_research_svc.llm.base import MockLLMClient  # noqa: E402

from platform_events.payloads.research import ResearchDirection, ResearchEventType  # noqa: E402

pytestmark = pytest.mark.unit

_CLASSIFY_OK = {
    "event_type": "hack_exploit",
    "symbols": ["ETH"],
    "direction": "bearish",
    "risk_flags": ["derisk"],
    "sentiment_score": -0.8,
    "confidence": 0.9,
    "horizon": "intraday",
    "summary": "bridge drained",
}
_CRITIQUE_OK = {"confidence": 0.8, "neutralize": False, "risk_flags": ["derisk"], "note": "fine"}


def _event(expected_direction: str = "bearish", expected_types: tuple[str, ...] = ("hack_exploit",)) -> Any:
    first = ba.load_events()[0]
    return ba.LabelledEvent(
        event_id=first.event_id,
        candidate=first.candidate,
        expected_direction=expected_direction,
        expected_types=expected_types,
    )


def test_dataset_labels_use_the_classifier_vocabulary() -> None:
    events = ba.load_events()

    directions = {d.value for d in ResearchDirection}
    types = {t.value for t in ResearchEventType}
    assert len(events) == len({e.event_id for e in events})
    assert all(e.expected_direction in directions for e in events)
    assert all(set(e.expected_types) <= types for e in events)
    assert {e.expected_direction for e in events} == directions


def test_percentile_is_nearest_rank() -> None:
    values = [float(v) for v in range(1, 21)]

    assert ba.percentile(values, 50) == 10.0
    assert ba.percentile(values, 95) == 19.0
    assert ba.percentile([], 95) == 0.0


@pytest.mark.asyncio
async def test_classify_one_scores_a_correct_answer() -> None:
    pipeline = ba.Pipeline("after", MockLLMClient(responses=[dict(_CLASSIFY_OK), dict(_CRITIQUE_OK)]))

    outcome = await ba.classify_one(pipeline, _event(), "m")

    assert outcome.ok
    assert outcome.direction_correct and outcome.type_correct
    assert [c.tool for c in outcome.calls] == ["classify_event_risk", "critique_event_risk"]
    assert all(c.first_try_valid and c.valid for c in outcome.calls)


@pytest.mark.asyncio
async def test_classify_one_counts_an_invalid_answer_as_a_dropped_miss() -> None:
    bad = {**_CLASSIFY_OK, "direction": "bullish"}
    pipeline = ba.Pipeline("before", MockLLMClient(responses=[bad]))

    outcome = await ba.classify_one(pipeline, _event(), "m")

    assert not outcome.ok
    assert not outcome.direction_correct and not outcome.type_correct
    assert len(outcome.calls) == 1
    assert not outcome.calls[0].valid


@pytest.mark.asyncio
async def test_a_retried_answer_is_valid_but_not_first_try() -> None:
    rejected = iter([0.0, 1.0])
    recorder = ba.RecordingClient(MockLLMClient(responses=[dict(_CRITIQUE_OK)]), lambda: next(rejected))
    schema = {"type": "object", "required": ["note"]}

    await recorder.structured_call(system="s", user="u", tool_name="t", input_schema=schema, model="m", max_tokens=8)

    assert recorder.calls[0].valid
    assert not recorder.calls[0].first_try_valid


def test_summarize_and_render() -> None:
    call = ba.CallRecord(tool="t", seconds=1.0, input_tokens=100, output_tokens=20, first_try_valid=True, valid=True)
    hit = ba.EventOutcome("a", True, "bearish", "hack_exploit", True, True, 2.0, (call, call))
    miss = ba.EventOutcome("b", False, None, None, False, False, 4.0, ())

    summary = ba.summarize([hit, miss])
    report = {"backend": "ollama", "model": "m", "before": summary, "after": summary}

    assert summary["pipeline_success"] == 0.5
    assert summary["schema_valid_first_try"] == 1.0
    assert summary["direction_accuracy"] == 0.5
    assert summary["latency_p95_s"] == 4.0
    assert summary["input_tokens_per_event"] == 100
    assert summary["call_errors"] == 0
    assert "| Direction accuracy | 50% | 50% |" in ba.render_markdown(report)


@pytest.mark.asyncio
async def test_baseline_ollama_client_returns_the_answer_unchecked() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.read()
        body = {"message": {"content": '{"direction": "bullish"}'}, "prompt_eval_count": 12, "eval_count": 3}
        return httpx.Response(200, json=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = BaselineOllamaClient(client=http)
        result = await client.structured_call(
            system="s", user="u", tool_name="t", input_schema={"type": "object"}, model="m", max_tokens=8
        )

    assert result.data == {"direction": "bullish"}
    assert (result.input_tokens, result.output_tokens) == (12, 3)
    assert b'"format"' in seen["body"]
