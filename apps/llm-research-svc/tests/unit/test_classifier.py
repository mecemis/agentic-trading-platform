"""Unit tests for EventClassifier (classify → self-critique tightening).

Uses MockLLMClient so the two passes are fully deterministic. The key
guarantees under test: confidence can only go DOWN, neutralize forces a
NO_ACTION reduce-only result, results are cached by source hash, and a bad
model response fails soft (returns None) rather than crashing.
"""

from __future__ import annotations

from datetime import UTC, datetime

from llm_research_svc.classifier import EventClassifier
from llm_research_svc.llm.base import MockLLMClient
from llm_research_svc.llm.cache import InMemoryCache
from llm_research_svc.models import EventCandidate

from platform_events.payloads.research import (
    ResearchDirection,
    ResearchEventType,
    ResearchRiskFlag,
)


def _candidate(source_hashes=("h1",)) -> EventCandidate:
    return EventCandidate(
        candidate_id="c1",
        title="Major DEX exploit drains $200M",
        body="An exploit on a large lending protocol...",
        source="news_rss",
        observed_at=datetime(2026, 7, 1, tzinfo=UTC),
        evidence_urls=["https://example.com/hack"],
        source_hashes=list(source_hashes),
        symbols=["ETH-USDT"],
    )


def _classify_data(**over) -> dict:
    base = {
        "event_type": "hack_exploit",
        "symbols": ["ETH-USDT"],
        "direction": "bearish",
        "risk_flags": ["reduce_only", "widen_stops"],
        "sentiment_score": -0.7,
        "confidence": 0.6,
        "horizon": "intraday",
        "summary": "Exploit -> contagion risk.",
    }
    base.update(over)
    return base


def _critique_data(**over) -> dict:
    base = {"confidence": 0.9, "neutralize": False, "risk_flags": ["reduce_only"], "note": "ok"}
    base.update(over)
    return base


def _classifier(mock: MockLLMClient, cache: InMemoryCache) -> EventClassifier:
    return EventClassifier(
        llm=mock,
        cache=cache,
        classify_model="claude-haiku-test",
        critique_model="claude-opus-test",
        prompt_version="v1",
    )


async def test_classify_produces_expected_draft():
    mock = MockLLMClient(responses=[_classify_data(), _critique_data(confidence=0.55)])
    clf = _classifier(mock, InMemoryCache())

    draft = (await clf.classify(_candidate())).draft

    assert draft is not None
    assert draft.event_type is ResearchEventType.HACK_EXPLOIT
    assert draft.direction is ResearchDirection.BEARISH
    assert draft.symbols == ["ETH-USDT"]
    assert draft.model_id == "claude-haiku-test"


async def test_self_critique_can_only_lower_confidence():
    # Critique tries to RAISE confidence 0.6 -> 0.9; code must clamp to 0.6.
    mock = MockLLMClient(responses=[_classify_data(confidence=0.6), _critique_data(confidence=0.9)])
    clf = _classifier(mock, InMemoryCache())

    draft = (await clf.classify(_candidate())).draft

    assert draft is not None
    assert draft.confidence == 0.6  # min(0.6, 0.9)


async def test_neutralize_forces_no_action_reduce_only():
    mock = MockLLMClient(
        responses=[
            _classify_data(direction="bearish", risk_flags=["derisk", "pause_strategy"]),
            _critique_data(neutralize=True, confidence=0.2),
        ]
    )
    clf = _classifier(mock, InMemoryCache())

    draft = (await clf.classify(_candidate())).draft

    assert draft is not None
    assert draft.direction is ResearchDirection.NEUTRAL
    assert draft.risk_flags == [ResearchRiskFlag.NO_ACTION]
    assert draft.confidence == 0.2


async def test_results_are_cached_by_source_hash():
    mock = MockLLMClient(responses=[_classify_data(), _critique_data()])
    cache = InMemoryCache()
    clf = _classifier(mock, cache)

    first = await clf.classify(_candidate(source_hashes=("hX",)))
    assert first.draft is not None
    assert len(mock.calls) == 2  # classify + critique
    assert len(first.calls) == 2  # both real calls captured for the audit trail

    # Same source hash -> both passes served from cache, no new LLM calls.
    second = await clf.classify(_candidate(source_hashes=("hX",)))
    assert second.draft is not None
    assert len(mock.calls) == 2
    assert second.calls == []  # cache hit -> no fresh audit rows (no model invoked)
    assert second.draft.confidence == first.draft.confidence


async def test_classify_captures_llm_call_audit_records():
    mock = MockLLMClient(responses=[_classify_data(), _critique_data()])
    clf = _classifier(mock, InMemoryCache())

    result = await clf.classify(_candidate())

    assert result.draft is not None
    assert [c["tag"] for c in result.calls] == ["classify", "critique"]
    classify_rec = result.calls[0]
    assert classify_rec["model_id"] == "claude-haiku-test"
    assert classify_rec["prompt_version"] == "v1"
    assert classify_rec["response"]["event_type"] == "hack_exploit"
    assert "Major DEX exploit" in classify_rec["request"]  # the real prompt is auditable
    assert "signal_id" not in classify_rec  # the runner stamps signal_id at persist time


async def test_bad_model_response_fails_soft():
    # Invalid enum for event_type -> pydantic rejects -> draft is None (calls still captured).
    mock = MockLLMClient(responses=[_classify_data(event_type="not_a_real_type"), _critique_data()])
    clf = _classifier(mock, InMemoryCache())

    result = await clf.classify(_candidate())

    assert result.draft is None
