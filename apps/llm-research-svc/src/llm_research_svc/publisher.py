"""Shadow publisher for validated research signals.

v1 publishes ONLY to ``research.signal.detected.shadow.{symbol}`` with the
envelope ``environment="shadow"``. Nothing consumes this subject — it is a
measurement/calibration stream. The ``shadow_only`` guard makes any attempt
to publish to the canonical (capital-path-visible) subject a hard error:
promotion is a deliberate, gated step that is not implemented here.
"""

from __future__ import annotations

from platform_config.nats_client import NatsBus
from platform_events import EventEnvelope, Subjects
from platform_events.payloads.research import ResearchSignalPayload
from platform_observability import get_logger

logger = get_logger(__name__)

_SOURCE = "llm-research-svc"
_EVENT_TYPE = "research.signal.detected"
_GLOBAL_SYMBOL = "GLOBAL"


class ShadowPublisher:
    """Publish validated signals to the shadow subject, one per symbol."""

    def __init__(self, *, nats: NatsBus, shadow_only: bool = True) -> None:
        self._nats = nats
        self._shadow_only = shadow_only

    async def publish(self, signal: ResearchSignalPayload) -> list[str]:
        """Publish ``signal`` per-symbol. Returns the subjects published to.

        A signal that names multiple symbols is fanned out to one message per
        symbol so per-symbol consumers can subscribe narrowly (mirrors the
        regime-agent per-symbol subject convention). MACRO signals (no symbols)
        publish once to the ``GLOBAL`` sentinel subject.
        """
        if not self._shadow_only:
            # Hard guardrail: promotion to paper/live is gated and unbuilt.
            raise RuntimeError(
                "ShadowPublisher refuses non-shadow publish: research signals are "
                "shadow-only in v1. Promotion is a gated step (see plan Merge point)."
            )

        symbols = signal.symbols or [_GLOBAL_SYMBOL]
        published: list[str] = []
        for symbol in symbols:
            envelope = EventEnvelope.create(
                event_type=_EVENT_TYPE,
                source=_SOURCE,
                environment="shadow",
                payload=signal.model_dump(mode="json"),
                metadata={
                    "model_id": signal.model_id,
                    "prompt_version": signal.prompt_version,
                    "signal_id": signal.signal_id,
                },
            )
            subject = Subjects.RESEARCH_SIGNAL_DETECTED_SHADOW.format(symbol=symbol)
            await self._nats.publish_event(subject, envelope)
            published.append(subject)

        logger.info(
            "research_signal_published_shadow",
            signal_id=signal.signal_id,
            event_type=signal.event_type.value,
            symbols=symbols,
            confidence=signal.confidence,
            risk_flags=[f.value for f in signal.risk_flags],
        )
        return published
