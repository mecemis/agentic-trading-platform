"""Unit tests for the shadow publisher."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from llm_research_svc.publisher import ShadowPublisher

from platform_events import EventEnvelope
from platform_events.payloads.research import (
    ResearchDirection,
    ResearchEventType,
    ResearchHorizon,
    ResearchRiskFlag,
    ResearchSignalPayload,
)


class _FakeBus:
    """Records publish_event calls without touching NATS."""

    def __init__(self) -> None:
        self.published: list[tuple[str, EventEnvelope]] = []

    async def publish_event(self, subject: str, envelope: Any) -> None:
        self.published.append((subject, envelope))


def _signal(symbols: list[str]) -> ResearchSignalPayload:
    return ResearchSignalPayload(
        signal_id="sig-1",
        event_type=ResearchEventType.HACK_EXPLOIT,
        symbols=symbols,
        direction=ResearchDirection.BEARISH,
        risk_flags=[ResearchRiskFlag.REDUCE_ONLY],
        sentiment_score=-0.8,
        confidence=0.9,
        horizon=ResearchHorizon.INTRADAY,
        summary="Exploit.",
        evidence_urls=["https://example.com/x"],
        source="news_rss",
        source_hashes=["h1"],
        model_id="claude-haiku-test",
        prompt_version="v1",
        observed_at=datetime.now(UTC),
        as_of=datetime.now(UTC),
        dedup_key="dk",
    )


async def test_publishes_one_shadow_message_per_symbol():
    bus = _FakeBus()
    pub = ShadowPublisher(nats=bus)  # type: ignore[arg-type]

    subjects = await pub.publish(_signal(["BTC-USDT", "ETH-USDT"]))

    assert subjects == [
        "research.signal.detected.shadow.BTC-USDT",
        "research.signal.detected.shadow.ETH-USDT",
    ]
    assert len(bus.published) == 2
    for _subject, env in bus.published:
        assert env.environment == "shadow"
        assert env.event_type == "research.signal.detected"


async def test_macro_signal_publishes_to_global():
    bus = _FakeBus()
    pub = ShadowPublisher(nats=bus)  # type: ignore[arg-type]

    subjects = await pub.publish(_signal([]))

    assert subjects == ["research.signal.detected.shadow.GLOBAL"]


async def test_non_shadow_publish_is_hard_error():
    bus = _FakeBus()
    pub = ShadowPublisher(nats=bus, shadow_only=False)  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="shadow-only"):
        await pub.publish(_signal(["BTC-USDT"]))
