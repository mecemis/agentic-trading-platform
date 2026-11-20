"""Store protocol + in-memory implementation (tests / single-process fallback)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from platform_events.payloads.research import ResearchSignalPayload


@dataclass(frozen=True, slots=True)
class OutcomeRecord:
    """Realized outcome for a signal, used for calibration.

    ``scoreable`` is False when the outcome could not be measured — no symbol to
    price (macro/regulatory events), or no candle data over the horizon. Such
    signals get a terminal row (so they leave the pending set) but carry NULL
    ``adverse``/``realized_return``/``brier`` and MUST be excluded from any Brier
    aggregation. Recording them as ``adverse=False`` instead would fabricate a
    "nothing happened" label and silently corrupt the calibration score.
    """

    signal_id: str
    horizon_end: datetime
    adverse: bool | None
    realized_return: float | None
    brier: float | None
    scoreable: bool = True


class SignalStore(Protocol):
    """Append-only persistence for the research pipeline."""

    async def append_signal(self, signal: ResearchSignalPayload, *, environment: str) -> bool:
        """Insert a signal. Returns True if newly inserted, False if duplicate."""
        ...

    async def append_llm_call(self, record: dict[str, Any]) -> None:
        """Persist an LLM prompt/response audit record."""
        ...

    async def record_outcome(self, outcome: OutcomeRecord) -> None:
        """Persist a realized outcome for calibration."""
        ...


class InMemoryResearchStore:
    """Process-local store for tests. Dedups on ``dedup_key``."""

    def __init__(self) -> None:
        self.signals: dict[str, ResearchSignalPayload] = {}
        self.llm_calls: list[dict[str, Any]] = []
        self.outcomes: dict[str, OutcomeRecord] = {}

    async def append_signal(self, signal: ResearchSignalPayload, *, environment: str) -> bool:
        if signal.dedup_key in self.signals:
            return False
        self.signals[signal.dedup_key] = signal
        return True

    async def append_llm_call(self, record: dict[str, Any]) -> None:
        self.llm_calls.append(record)

    async def record_outcome(self, outcome: OutcomeRecord) -> None:
        self.outcomes[outcome.signal_id] = outcome
