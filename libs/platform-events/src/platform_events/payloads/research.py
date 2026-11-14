"""LLM research-layer event payloads.

The research layer (``llm-research-svc``) is an **advisory** event
classifier: it interprets unstructured / structured market events (token
unlocks, listings, ETF flows, depegs, hacks, regulatory actions) and emits
a :class:`ResearchSignalPayload` describing the *risk* the event poses.

Critical invariant #1 (AI agents are advisory, never executive) is enforced
at the **type level** here:

* :class:`ResearchDirection` has no exposure-increasing member — only
  ``BEARISH`` / ``NEUTRAL``. A v1 research signal can never say "go long".
* :class:`ResearchRiskFlag` is a reduce-only vocabulary — every member
  either reduces exposure, pauses a strategy, tightens risk, or is a
  no-op. There is no flag that opens or increases a position.

So even a maximally-confident LLM output, if it were somehow wired to the
capital path, could only ever *de-risk*. The service additionally runs a
deterministic gateway before publishing (see ``llm_research_svc.gateway``)
and in v1 publishes **shadow-only** on ``research.signal.detected.shadow.*``.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class ResearchEventType(StrEnum):
    """Classified type of the underlying market event.

    Structured events (``TOKEN_UNLOCK`` .. ``STABLECOIN_DEPEG``) are
    sourced from ``narrative.observations``; news-driven events
    (``HACK_EXPLOIT`` .. ``MACRO``) come from the news adapters.
    ``OTHER`` is the catch-all the gateway drops unless whitelisted.
    """

    TOKEN_UNLOCK = "token_unlock"
    LISTING = "listing"
    DELISTING = "delisting"
    ETF_FLOW = "etf_flow"
    STABLECOIN_DEPEG = "stablecoin_depeg"
    HACK_EXPLOIT = "hack_exploit"
    REGULATORY = "regulatory"
    EXCHANGE_HALT = "exchange_halt"
    MACRO = "macro"
    OTHER = "other"


class ResearchDirection(StrEnum):
    """Directional lean of the signal.

    Deliberately has **no** bullish/long member in v1: the research layer
    is a reduce-only risk filter, so the only expressible leans are
    "this is bad" (``BEARISH``) or "no directional view" (``NEUTRAL``).
    """

    BEARISH = "bearish"
    NEUTRAL = "neutral"


class ResearchRiskFlag(StrEnum):
    """Reduce-only action vocabulary.

    Every member is non-exposure-increasing:

    * ``REDUCE_ONLY`` — allow only position-reducing orders on the symbol.
    * ``PAUSE_STRATEGY`` — halt new entries for strategies on the symbol.
    * ``WIDEN_STOPS`` — expect elevated volatility; loosen stop distance.
    * ``DERISK`` — actively trim exposure toward flat.
    * ``NO_ACTION`` — informational; no risk action warranted.
    """

    REDUCE_ONLY = "reduce_only"
    PAUSE_STRATEGY = "pause_strategy"
    WIDEN_STOPS = "widen_stops"
    DERISK = "derisk"
    NO_ACTION = "no_action"


class ResearchHorizon(StrEnum):
    """Expected time horizon over which the risk is relevant."""

    INTRADAY = "intraday"
    SWING = "swing"
    MULTI_DAY = "multi_day"


class ResearchSignalPayload(BaseModel):
    """Advisory event-risk signal emitted by ``llm-research-svc``.

    Immutable. Carried inside an :class:`~platform_events.envelope.EventEnvelope`
    with ``event_type="research.signal.detected"``. In v1 the envelope's
    ``environment`` is always ``"shadow"`` and it is published only on
    :attr:`~platform_events.subjects.Subjects.RESEARCH_SIGNAL_DETECTED_SHADOW`.
    """

    model_config = {"frozen": True}

    signal_id: str = Field(description="UUIDv7 identifier for this signal.")
    event_type: ResearchEventType
    symbols: list[str] = Field(
        default_factory=list,
        description="Affected platform symbols (e.g. 'SOL-USDT'). Empty for MACRO.",
    )
    direction: ResearchDirection = ResearchDirection.NEUTRAL
    risk_flags: list[ResearchRiskFlag] = Field(
        min_length=1,
        description="Reduce-only actions. At least one (use NO_ACTION for informational).",
    )
    sentiment_score: float = Field(
        ge=-1.0,
        le=1.0,
        description="Advisory sentiment in [-1, 1] (negative = bearish). Not capital-bearing.",
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Calibrated confidence in [0, 1]. Hard-gated before publish; Brier-tracked.",
    )
    horizon: ResearchHorizon = ResearchHorizon.SWING
    summary: str = Field(description="Short human-readable rationale.")
    evidence_urls: list[str] = Field(
        min_length=1,
        description="Supporting source URLs. At least one; gateway verifies well-formedness.",
    )
    source: str = Field(description="Adapter that surfaced the underlying event.")
    source_hashes: list[str] = Field(
        default_factory=list,
        description="Content hashes of source material — LLM cache key + reproducibility.",
    )
    model_id: str = Field(description="Pinned LLM model id used for classification.")
    prompt_version: str = Field(description="Prompt template version, for reproducibility/audit.")
    observed_at: datetime = Field(description="When the underlying event occurred/was observed (PIT).")
    as_of: datetime = Field(description="Decision time (producer clock via get_clock()).")
    dedup_key: str = Field(description="Idempotency natural key for at-least-once delivery.")


__all__ = [
    "ResearchDirection",
    "ResearchEventType",
    "ResearchHorizon",
    "ResearchRiskFlag",
    "ResearchSignalPayload",
]
