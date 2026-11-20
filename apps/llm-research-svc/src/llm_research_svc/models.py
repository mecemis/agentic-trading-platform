"""Internal domain models for the research pipeline.

Flow:  ingestion → ``EventCandidate`` → classifier → ``ResearchSignalDraft``
       → gateway → ``ResearchSignalPayload`` (the wire contract) → publish.

``EventCandidate`` is the normalized input the LLM classifies. It carries
provenance (source, hashes, evidence, observed_at) so the draft — and
ultimately the published signal — is fully auditable/reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from platform_events.payloads.research import (
    ResearchDirection,
    ResearchEventType,
    ResearchHorizon,
    ResearchRiskFlag,
)


@dataclass(frozen=True, slots=True)
class EventCandidate:
    """A normalized, pre-classification event from any ingestion adapter."""

    candidate_id: str
    title: str
    body: str
    source: str
    observed_at: datetime
    evidence_urls: list[str] = field(default_factory=list)
    source_hashes: list[str] = field(default_factory=list)
    # Structured sources (narrative.observations) can hint the type + symbols;
    # news candidates leave these as defaults and let the LLM decide.
    event_type_hint: ResearchEventType | None = None
    symbols: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ResearchSignalDraft:
    """Classifier output — validated by the gateway before it becomes a payload.

    Deliberately mirrors :class:`~platform_events.payloads.research.ResearchSignalPayload`
    minus the fields the gateway/publisher fill in (``signal_id``, ``as_of``,
    ``dedup_key``).
    """

    event_type: ResearchEventType
    symbols: list[str]
    direction: ResearchDirection
    risk_flags: list[ResearchRiskFlag]
    sentiment_score: float
    confidence: float
    horizon: ResearchHorizon
    summary: str
    evidence_urls: list[str]
    source: str
    source_hashes: list[str]
    observed_at: datetime
    model_id: str
    prompt_version: str
