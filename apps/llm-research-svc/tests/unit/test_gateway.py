"""Unit tests for the deterministic validation gateway."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from llm_research_svc.gateway import (
    InMemoryRateLimiter,
    InMemorySeenStore,
    ResearchGateway,
)
from llm_research_svc.models import ResearchSignalDraft

from platform_events.payloads.research import (
    ResearchDirection,
    ResearchEventType,
    ResearchHorizon,
    ResearchRiskFlag,
)


def _draft(**over) -> ResearchSignalDraft:
    base = dict(
        event_type=ResearchEventType.TOKEN_UNLOCK,
        symbols=["SOL-USDT"],
        direction=ResearchDirection.BEARISH,
        risk_flags=[ResearchRiskFlag.REDUCE_ONLY],
        sentiment_score=-0.5,
        confidence=0.8,
        horizon=ResearchHorizon.SWING,
        summary="Unlock overhang.",
        evidence_urls=["https://defillama.com/unlocks/solana"],
        source="defillama_unlocks",
        source_hashes=["h1"],
        observed_at=datetime.now(UTC),
        model_id="claude-haiku-test",
        prompt_version="v1",
    )
    base.update(over)
    return ResearchSignalDraft(**base)


def _gateway(**over) -> ResearchGateway:
    kwargs = dict(confidence_min=0.7, staleness_ttl_s=86400)
    kwargs.update(over)
    return ResearchGateway(**kwargs)


def test_valid_draft_accepted_and_builds_payload():
    dec = _gateway().validate(_draft())
    assert dec.accepted is True
    assert dec.signal is not None
    sig = dec.signal
    assert sig.signal_id  # generated
    assert sig.dedup_key  # generated
    assert sig.as_of is not None
    assert sig.direction is ResearchDirection.BEARISH


def test_neutral_direction_dropped():
    dec = _gateway().validate(_draft(direction=ResearchDirection.NEUTRAL))
    assert dec.accepted is False
    assert dec.reason == "neutral"


def test_no_action_only_dropped():
    dec = _gateway().validate(_draft(risk_flags=[ResearchRiskFlag.NO_ACTION]))
    assert dec.accepted is False
    assert dec.reason == "no_action"


def test_low_confidence_dropped():
    dec = _gateway(confidence_min=0.7).validate(_draft(confidence=0.5))
    assert dec.accepted is False
    assert dec.reason == "low_confidence"


def test_stale_event_dropped():
    old = datetime.now(UTC) - timedelta(days=2)
    dec = _gateway(staleness_ttl_s=86400).validate(_draft(observed_at=old))
    assert dec.accepted is False
    assert dec.reason == "stale"


def test_missing_evidence_dropped():
    dec = _gateway().validate(_draft(evidence_urls=["not-a-url", ""]))
    assert dec.accepted is False
    assert dec.reason == "no_evidence"


def test_duplicate_dropped_second_time():
    gw = _gateway(seen=InMemorySeenStore())
    d = _draft()
    first = gw.validate(d)
    second = gw.validate(_draft())  # identical -> same dedup key
    assert first.accepted is True
    assert second.accepted is False
    assert second.reason == "duplicate"


def test_rate_limit_dropped():
    gw = _gateway(rate_limiter=InMemoryRateLimiter(window_s=3600, max_events=1))
    # Different source hashes -> not duplicates, same symbol+event_type -> rate-limited.
    first = gw.validate(_draft(source_hashes=["a"]))
    second = gw.validate(_draft(source_hashes=["b"]))
    assert first.accepted is True
    assert second.accepted is False
    assert second.reason == "rate_limited"


def test_accepted_signal_only_carries_wellformed_evidence():
    dec = _gateway().validate(_draft(evidence_urls=["https://ok.example/x", "garbage", "ftp://no"]))
    assert dec.accepted is True
    assert dec.signal is not None
    assert dec.signal.evidence_urls == ["https://ok.example/x"]
