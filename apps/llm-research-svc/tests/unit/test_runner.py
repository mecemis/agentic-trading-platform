"""Unit tests for the end-to-end research cycle (mocked I/O)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from llm_research_svc.classifier import EventClassifier
from llm_research_svc.gateway import ResearchGateway
from llm_research_svc.llm.base import MockLLMClient
from llm_research_svc.llm.cache import InMemoryCache
from llm_research_svc.models import EventCandidate
from llm_research_svc.publisher import ShadowPublisher
from llm_research_svc.runner import ResearchRunner
from llm_research_svc.store.base import InMemoryResearchStore


class _FakeAdapter:
    def __init__(self, name: str, candidates: list[EventCandidate], *, raises: bool = False) -> None:
        self.name = name
        self._candidates = candidates
        self._raises = raises

    async def fetch(self) -> list[EventCandidate]:
        if self._raises:
            raise RuntimeError("adapter down")
        return self._candidates


class _FakeBus:
    def __init__(self) -> None:
        self.published: list[tuple[str, Any]] = []

    async def publish_event(self, subject: str, envelope: Any) -> None:
        self.published.append((subject, envelope))


def _candidate(source_hashes: list[str]) -> EventCandidate:
    return EventCandidate(
        candidate_id="c-" + source_hashes[0],
        title="Exchange halts SOL withdrawals",
        body="...",
        source="news_rss",
        observed_at=datetime.now(UTC),
        evidence_urls=["https://example.com/x"],
        source_hashes=source_hashes,
        symbols=["SOL-USDT"],
    )


def _classify_data(confidence: float = 0.85) -> dict:
    return {
        "event_type": "exchange_halt",
        "symbols": ["SOL-USDT"],
        "direction": "bearish",
        "risk_flags": ["reduce_only"],
        "sentiment_score": -0.6,
        "confidence": confidence,
        "horizon": "intraday",
        "summary": "Halt -> exit risk.",
    }


def _critique_data(confidence: float = 0.85) -> dict:
    return {"confidence": confidence, "neutralize": False, "risk_flags": ["reduce_only"], "note": "ok"}


def _runner(
    mock: MockLLMClient,
    *,
    bus: _FakeBus,
    store: InMemoryResearchStore,
    adapters: list,
    max_candidates_per_cycle: int = 0,
) -> ResearchRunner:
    classifier = EventClassifier(
        llm=mock,
        cache=InMemoryCache(),
        classify_model="m-classify",
        critique_model="m-critique",
        prompt_version="v1",
    )
    return ResearchRunner(
        adapters=adapters,
        classifier=classifier,
        gateway=ResearchGateway(confidence_min=0.7, staleness_ttl_s=86400),
        publisher=ShadowPublisher(nats=bus),  # type: ignore[arg-type]
        store=store,
        max_candidates_per_cycle=max_candidates_per_cycle,
    )


async def test_cycle_publishes_accepted_signal():
    mock = MockLLMClient(responses=[_classify_data(), _critique_data()])
    bus, store = _FakeBus(), InMemoryResearchStore()
    runner = _runner(mock, bus=bus, store=store, adapters=[_FakeAdapter("a", [_candidate(["h1"])])])

    stats = await runner.run_cycle()

    assert stats.candidates == 1
    assert stats.published == 1
    assert len(bus.published) == 1
    assert len(store.signals) == 1


async def test_published_signal_persists_llm_call_audit_rows():
    # The two LLM passes (classify + critique) must be persisted against the
    # published signal_id — the audit trail that makes the model reproducible.
    mock = MockLLMClient(responses=[_classify_data(), _critique_data()])
    bus, store = _FakeBus(), InMemoryResearchStore()
    runner = _runner(mock, bus=bus, store=store, adapters=[_FakeAdapter("a", [_candidate(["h1"])])])

    await runner.run_cycle()

    signal_id = next(iter(store.signals.values())).signal_id
    assert [c["tag"] for c in store.llm_calls] == ["classify", "critique"]
    assert {c["signal_id"] for c in store.llm_calls} == {signal_id}


async def test_dropped_signal_persists_no_llm_calls():
    # A dropped (low-confidence) candidate publishes nothing, so no audit rows.
    mock = MockLLMClient(responses=[_classify_data(confidence=0.5), _critique_data(confidence=0.5)])
    bus, store = _FakeBus(), InMemoryResearchStore()
    runner = _runner(mock, bus=bus, store=store, adapters=[_FakeAdapter("a", [_candidate(["h1"])])])

    await runner.run_cycle()

    assert store.llm_calls == []


async def test_cycle_drops_low_confidence():
    mock = MockLLMClient(responses=[_classify_data(confidence=0.5), _critique_data(confidence=0.5)])
    bus, store = _FakeBus(), InMemoryResearchStore()
    runner = _runner(mock, bus=bus, store=store, adapters=[_FakeAdapter("a", [_candidate(["h1"])])])

    stats = await runner.run_cycle()

    assert stats.published == 0
    assert stats.dropped == 1
    assert bus.published == []


async def test_adapter_failure_is_fail_soft():
    mock = MockLLMClient(responses=[_classify_data(), _critique_data()])
    bus, store = _FakeBus(), InMemoryResearchStore()
    adapters = [
        _FakeAdapter("bad", [], raises=True),
        _FakeAdapter("good", [_candidate(["h1"])]),
    ]
    runner = _runner(mock, bus=bus, store=store, adapters=adapters)

    stats = await runner.run_cycle()

    assert stats.published == 1  # good adapter still processed despite bad one


async def test_cycle_caps_candidates():
    # 3 candidates gathered, cap=2 -> only 2 classified. Two LLM responses per
    # classified candidate (classify + critique) = 4 scripted responses.
    mock = MockLLMClient(responses=[_classify_data(), _critique_data()] * 2)
    bus, store = _FakeBus(), InMemoryResearchStore()
    adapter = _FakeAdapter("a", [_candidate(["h1"]), _candidate(["h2"]), _candidate(["h3"])])
    runner = _runner(mock, bus=bus, store=store, adapters=[adapter], max_candidates_per_cycle=2)

    stats = await runner.run_cycle()

    assert stats.candidates == 2  # capped
    assert stats.published == 2
    assert len(mock.calls) == 4  # 2 candidates x (classify + critique)


async def test_duplicate_dropped_on_second_cycle():
    mock = MockLLMClient(responses=[_classify_data(), _critique_data()])
    bus, store = _FakeBus(), InMemoryResearchStore()
    adapter = _FakeAdapter("a", [_candidate(["h1"])])
    runner = _runner(mock, bus=bus, store=store, adapters=[adapter])

    first = await runner.run_cycle()
    second = await runner.run_cycle()  # same candidate -> gateway dedup

    assert first.published == 1
    assert second.published == 0
    assert second.dropped == 1
    assert len(bus.published) == 1
