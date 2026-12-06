"""NATS JetStream stream configuration constants.

Each stream groups related subjects under a single durable stream with
the appropriate retention policy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True, slots=True)
class StreamConfig:
    """Declarative JetStream stream configuration."""

    name: str
    subjects: list[str] = field(default_factory=list)
    retention: Literal["limits", "interest", "workqueue"] = "limits"
    max_age_hours: int = 168  # 7 days default
    description: str = ""


class Streams:
    """Pre-defined JetStream streams for the platform."""

    MARKET = StreamConfig(
        name="MARKET",
        subjects=["market.>"],
        retention="limits",
        max_age_hours=168,
        description="Raw and normalised market data (candles, tickers, order books).",
    )

    FEATURES = StreamConfig(
        name="FEATURES",
        subjects=["features.>"],
        retention="limits",
        max_age_hours=72,
        description="Computed feature vectors and derived indicators.",
    )

    SIGNALS = StreamConfig(
        name="SIGNALS",
        subjects=["signals.>"],
        retention="limits",
        max_age_hours=168,
        description="Regime detections and signal intents through the approval chain.",
    )

    ORDERS = StreamConfig(
        name="ORDERS",
        subjects=["orders.>"],
        retention="limits",
        max_age_hours=720,
        description="Order lifecycle events (created, filled, terminal).",
    )

    PORTFOLIO = StreamConfig(
        name="PORTFOLIO",
        subjects=["portfolio.>"],
        retention="limits",
        max_age_hours=720,
        description="Position, balance, allocation, and analytics updates.",
    )

    EVALUATION = StreamConfig(
        name="EVALUATION",
        subjects=["eval.>"],
        retention="limits",
        max_age_hours=2160,
        description="Strategy evaluation and performance snapshots.",
    )

    GOVERNANCE = StreamConfig(
        name="GOVERNANCE",
        subjects=["gov.>"],
        retention="limits",
        max_age_hours=8760,
        description="Strategy promotion and governance decisions.",
    )

    RESEARCH = StreamConfig(
        name="RESEARCH",
        subjects=["research.>"],
        retention="limits",
        max_age_hours=720,  # 30 days — long enough to join signals to realized outcomes
        description="Advisory LLM event-risk signals (shadow-mode) from llm-research-svc.",
    )

    SYSTEM = StreamConfig(
        name="SYSTEM",
        subjects=["system.>"],
        retention="limits",
        max_age_hours=72,
        description="Agent heartbeats, health checks, and operational events.",
    )

    AUDIT = StreamConfig(
        name="AUDIT",
        # risk.audit carries the risk engine's per-decision audit records.
        subjects=["audit.>", "risk.audit"],
        retention="limits",
        max_age_hours=8760,
        description="Immutable audit trail of all human and system overrides.",
    )

    @classmethod
    def all(cls) -> list[StreamConfig]:
        """Every declared stream, in definition order."""
        return [value for value in vars(cls).values() if isinstance(value, StreamConfig)]

    @classmethod
    def for_subject(cls, subject: str) -> str | None:
        """Resolve the JetStream stream that owns ``subject`` (canonical map).

        Matches ``subject`` against each stream's declared subject filters,
        stripping the trailing ``.>`` / ``.*`` wildcard token so the comparison
        is on the literal prefix. Returns the stream name, or ``None`` if no
        stream claims the subject.

        Prefer passing the result to ``bus.subscribe(stream=...)`` explicitly:
        nats-py's own subject->stream auto-discovery returns NotFound for a
        LITERAL subject (e.g. ``gov.kill_switch.engaged``) covered by a WILDCARD
        stream (``gov.>``), which silently drops the push subscription. This
        resolver is the single source of truth for that mapping — derived from
        the stream definitions above so it can never drift from them.
        """
        for stream in cls.all():
            for pattern in stream.subjects:
                root = pattern.rstrip(">").rstrip("*").rstrip(".")
                if subject == root or subject.startswith(f"{root}."):
                    return stream.name
        return None
