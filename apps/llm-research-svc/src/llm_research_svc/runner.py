"""Research cycle orchestration: ingest → classify → gateway → publish + persist.

One ``run_cycle`` gathers candidates from every adapter (fail-soft per adapter),
classifies each (fail-soft per candidate), validates through the deterministic
gateway, and — only for accepted, newly-stored signals — publishes to the shadow
subject. Every stage is metered. The store insert is the authoritative dedup
(the in-gateway seen-set is a fast pre-filter).
"""

from __future__ import annotations

from dataclasses import dataclass

from llm_research_svc.classifier import EventClassifier
from llm_research_svc.gateway import ResearchGateway
from llm_research_svc.ingest.normalizer import IngestAdapter
from llm_research_svc.models import EventCandidate
from llm_research_svc.observability import (
    confidence_hist,
    signals_total,
    source_errors_total,
    ticks_total,
)
from llm_research_svc.publisher import ShadowPublisher
from llm_research_svc.store.base import SignalStore
from platform_observability import get_logger

logger = get_logger(__name__)


@dataclass
class CycleStats:
    """Per-cycle counters (also returned for tests / logging)."""

    candidates: int = 0
    published: int = 0
    dropped: int = 0
    duplicates: int = 0
    classify_failures: int = 0


class ResearchRunner:
    """Composes the pipeline stages into one cycle."""

    def __init__(
        self,
        *,
        adapters: list[IngestAdapter],
        classifier: EventClassifier,
        gateway: ResearchGateway,
        publisher: ShadowPublisher,
        store: SignalStore,
        environment: str = "shadow",
        max_candidates_per_cycle: int = 0,
    ) -> None:
        self._adapters = adapters
        self._classifier = classifier
        self._gateway = gateway
        self._publisher = publisher
        self._store = store
        self._environment = environment
        self._max_candidates = max_candidates_per_cycle

    def set_classifier(self, classifier: EventClassifier) -> None:
        """Swap the classifier — used by the control loop on a live model switch."""
        self._classifier = classifier

    @property
    def classify_model(self) -> str:
        """The model the current classifier classifies with (for change detection)."""
        return self._classifier._classify_model  # noqa: SLF001 — same package

    async def run_cycle(self) -> CycleStats:
        stats = CycleStats()
        try:
            candidates = await self._gather()
            if self._max_candidates and len(candidates) > self._max_candidates:
                logger.info("research_cycle_capped", gathered=len(candidates), cap=self._max_candidates)
                candidates = candidates[: self._max_candidates]
            stats.candidates = len(candidates)
            for candidate in candidates:
                await self._process(candidate, stats)
            ticks_total.labels(status="ok").inc()
        except Exception:
            ticks_total.labels(status="error").inc()
            logger.exception("research_cycle_failed")
            raise
        logger.info(
            "research_cycle_complete",
            candidates=stats.candidates,
            published=stats.published,
            dropped=stats.dropped,
            duplicates=stats.duplicates,
            classify_failures=stats.classify_failures,
        )
        return stats

    async def _gather(self) -> list[EventCandidate]:
        out: list[EventCandidate] = []
        for adapter in self._adapters:
            name = getattr(adapter, "name", type(adapter).__name__)
            try:
                out.extend(await adapter.fetch())
            except Exception as exc:  # noqa: BLE001 — one adapter must not kill the cycle
                source_errors_total.labels(adapter=name).inc()
                logger.warning("adapter_fetch_failed", adapter=name, error=str(exc))
        return out

    async def _process(self, candidate: EventCandidate, stats: CycleStats) -> None:
        result = await self._classifier.classify(candidate)
        draft = result.draft
        if draft is None:
            stats.classify_failures += 1
            return

        decision = self._gateway.validate(draft)
        event_type = draft.event_type.value
        if not decision.accepted or decision.signal is None:
            signals_total.labels(
                event_type=event_type, outcome="dropped", drop_reason=decision.reason or "unknown"
            ).inc()
            stats.dropped += 1
            return

        signal = decision.signal
        inserted = await self._store.append_signal(signal, environment=self._environment)
        if not inserted:
            signals_total.labels(event_type=event_type, outcome="dropped", drop_reason="duplicate_store").inc()
            stats.duplicates += 1
            return

        await self._persist_llm_calls(result.calls, signal_id=signal.signal_id)
        await self._publisher.publish(signal)
        confidence_hist.observe(signal.confidence)
        signals_total.labels(event_type=event_type, outcome="published", drop_reason="none").inc()
        stats.published += 1

    async def _persist_llm_calls(self, calls: list[dict[str, object]], *, signal_id: str) -> None:
        """Write the audit rows that produced this signal. Fail-soft: a bad audit
        write must not drop an already-stored, about-to-publish signal."""
        for call in calls:
            try:
                await self._store.append_llm_call({**call, "signal_id": signal_id})
            except Exception as exc:  # noqa: BLE001 — audit failure must not kill the cycle
                logger.warning("llm_call_persist_failed", signal_id=signal_id, error=str(exc))
