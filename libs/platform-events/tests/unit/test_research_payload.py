"""Contract tests for the research.signal.v1 payload, subjects, and stream.

The research layer is advisory + reduce-only by construction. These tests
pin the type-level guarantees (no bullish direction, reduce-only flag
vocabulary, bounded scores) and the envelope/subject/stream wiring the
shadow publisher depends on.
"""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from platform_events import (
    SCHEMA_MINOR,
    EventEnvelope,
    ResearchDirection,
    ResearchEventType,
    ResearchHorizon,
    ResearchRiskFlag,
    ResearchSignalPayload,
    Subjects,
)
from platform_events.streams import Streams


def _payload_kwargs(**overrides) -> dict:
    base = {
        "signal_id": "sig-1",
        "event_type": ResearchEventType.TOKEN_UNLOCK,
        "symbols": ["SOL-USDT"],
        "direction": ResearchDirection.BEARISH,
        "risk_flags": [ResearchRiskFlag.REDUCE_ONLY],
        "sentiment_score": -0.4,
        "confidence": 0.82,
        "horizon": ResearchHorizon.SWING,
        "summary": "Large SOL cliff unlock in 48h; supply overhang.",
        "evidence_urls": ["https://defillama.com/unlocks/solana"],
        "source": "defillama_unlocks",
        "source_hashes": ["abc123"],
        "model_id": "claude-haiku-4-5-20251001",
        "prompt_version": "v1",
        "observed_at": datetime(2026, 7, 1, tzinfo=UTC),
        "as_of": datetime(2026, 7, 1, tzinfo=UTC),
        "dedup_key": "token_unlock:SOL-USDT:2026-07-01:abc123",
    }
    base.update(overrides)
    return base


def test_valid_payload_constructs_and_serializes():
    p = ResearchSignalPayload(**_payload_kwargs())
    dumped = p.model_dump(mode="json")
    assert dumped["event_type"] == "token_unlock"
    assert dumped["direction"] == "bearish"
    assert dumped["risk_flags"] == ["reduce_only"]
    # Frozen: round-trips back to the same model.
    assert ResearchSignalPayload.model_validate(dumped) == p


def test_payload_is_frozen():
    p = ResearchSignalPayload(**_payload_kwargs())
    with pytest.raises(ValidationError):
        p.confidence = 0.99  # type: ignore[misc]


def test_sentiment_and_confidence_bounds():
    with pytest.raises(ValidationError):
        ResearchSignalPayload(**_payload_kwargs(sentiment_score=-1.5))
    with pytest.raises(ValidationError):
        ResearchSignalPayload(**_payload_kwargs(sentiment_score=1.5))
    with pytest.raises(ValidationError):
        ResearchSignalPayload(**_payload_kwargs(confidence=-0.1))
    with pytest.raises(ValidationError):
        ResearchSignalPayload(**_payload_kwargs(confidence=1.1))
    # Boundaries OK.
    ResearchSignalPayload(**_payload_kwargs(sentiment_score=-1.0, confidence=0.0))
    ResearchSignalPayload(**_payload_kwargs(sentiment_score=1.0, confidence=1.0))


def test_risk_flags_and_evidence_require_at_least_one():
    with pytest.raises(ValidationError):
        ResearchSignalPayload(**_payload_kwargs(risk_flags=[]))
    with pytest.raises(ValidationError):
        ResearchSignalPayload(**_payload_kwargs(evidence_urls=[]))


def test_direction_has_no_exposure_increasing_member():
    """Invariant #1 at the type level: v1 can never say 'go long'."""
    assert {d.value for d in ResearchDirection} == {"bearish", "neutral"}
    assert not any("bull" in d.value or "long" in d.value for d in ResearchDirection)


def test_risk_flag_vocabulary_is_reduce_only():
    """No flag may open or increase exposure."""
    assert {f.value for f in ResearchRiskFlag} == {
        "reduce_only",
        "pause_strategy",
        "widen_stops",
        "derisk",
        "no_action",
    }
    banned = ("open", "increase", "long", "buy", "add", "scale_in")
    assert not any(token in f.value for f in ResearchRiskFlag for token in banned)


def test_macro_signal_allows_empty_symbols():
    p = ResearchSignalPayload(**_payload_kwargs(event_type=ResearchEventType.MACRO, symbols=[]))
    assert p.symbols == []


def test_envelope_roundtrip_shadow_environment():
    p = ResearchSignalPayload(**_payload_kwargs())
    env = EventEnvelope.create(
        event_type="research.signal.detected",
        source="llm-research-svc",
        environment="shadow",
        payload=p.model_dump(mode="json"),
        metadata={"model_id": p.model_id, "prompt_version": p.prompt_version},
    )
    # Serialize -> validate -> compatible (schema minor was bumped additively).
    reparsed = EventEnvelope.model_validate(env.model_dump())
    reparsed.assert_compatible()
    assert reparsed.environment == "shadow"
    assert ResearchSignalPayload.model_validate(reparsed.payload) == p


def test_subject_formatting():
    assert (
        Subjects.RESEARCH_SIGNAL_DETECTED_SHADOW.format(symbol="SOL-USDT") == "research.signal.detected.shadow.SOL-USDT"
    )
    assert Subjects.RESEARCH_SIGNAL_DETECTED.format(symbol="GLOBAL") == "research.signal.detected.GLOBAL"
    # Shadow subject is captured by the RESEARCH stream's research.> filter.
    assert Streams.RESEARCH.subjects == ["research.>"]
    assert Streams.RESEARCH.name == "RESEARCH"


def test_schema_minor_bumped_for_additive_change():
    assert SCHEMA_MINOR >= 1
