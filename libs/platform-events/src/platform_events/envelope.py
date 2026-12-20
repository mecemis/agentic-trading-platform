"""Event envelope -- the canonical wrapper for every platform event."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from platform_config.clock import get_clock

# Schema contract version. Consumers MUST reject envelopes with a
# ``schema_version`` whose major component they do not support, and
# SHOULD log-and-DLQ envelopes whose minor component is higher than
# theirs. Bump MAJOR for breaking payload changes, MINOR for additive
# changes, PATCH for documentation-only.
SCHEMA_MAJOR: int = 1
SCHEMA_MINOR: int = 4  # +trail_distance_bps on the intent chain (additive)
SCHEMA_PATCH: int = 0
SCHEMA_VERSION: str = f"{SCHEMA_MAJOR}.{SCHEMA_MINOR}.{SCHEMA_PATCH}"


#: The environments an event can belong to. ``live`` is deliberately absent.
TradingEnv = Literal["paper", "backtest", "shadow"]


class SchemaVersionError(ValueError):
    """Raised when an envelope's schema_version is incompatible."""


def _uuid7_hex() -> str:
    """Generate a time-ordered UUID string.

    Uses UUIDv7 when available (Python 3.13+), falls back to UUIDv4.
    UUIDv7 is preferred because it's time-sortable, which makes event
    ordering deterministic for events created within the same process.
    """
    if hasattr(uuid, "uuid7"):
        return str(uuid.uuid7())
    return str(uuid.uuid4())


def _parse_semver(value: str) -> tuple[int, int, int]:
    try:
        parts = value.split(".")
        if len(parts) != 3:
            raise ValueError
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except (ValueError, AttributeError) as exc:
        msg = f"Invalid semver string: {value!r}"
        raise SchemaVersionError(msg) from exc


class EventEnvelope(BaseModel):
    """Canonical event wrapper used on every NATS message.

    All fields are immutable after creation.  Use the :meth:`create`
    factory to build envelopes with auto-generated ``event_id`` and
    ``timestamp``.
    """

    model_config = {"frozen": True}

    event_id: str = Field(description="UUIDv7 event identifier.")
    event_type: str = Field(description="Dot-delimited event type string.")
    timestamp: datetime = Field(description="UTC timestamp of event creation.")
    source: str = Field(description="Service or agent that produced the event.")
    version: str = Field(default="1.0.0", description="Producer/semantic version.")
    schema_version: str = Field(
        default=SCHEMA_VERSION,
        description=(
            "Envelope+payload schema contract version (semver). "
            "Consumers must check major compatibility before parsing payload."
        ),
    )
    trace_id: str = Field(description="Distributed trace identifier.")
    causation_id: str | None = Field(
        default=None,
        description="ID of the event that caused this event.",
    )
    environment: TradingEnv = Field(
        description="Trading environment the event belongs to.",
    )
    payload: dict[str, Any] = Field(description="Event-specific payload data.")
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional metadata (tags, routing hints, etc.).",
    )

    @classmethod
    def create(
        cls,
        *,
        event_type: str,
        source: str,
        environment: TradingEnv,
        payload: dict[str, Any],
        trace_id: str | None = None,
        causation_id: str | None = None,
        version: str = "1.0.0",
        schema_version: str = SCHEMA_VERSION,
        metadata: dict[str, Any] | None = None,
    ) -> EventEnvelope:
        """Build an envelope with auto-generated ``event_id`` and ``timestamp``.

        The timestamp is obtained from the platform :func:`get_clock` so
        that simulated / backtested events receive deterministic times.
        """
        return cls(
            event_id=_uuid7_hex(),
            event_type=event_type,
            timestamp=get_clock().now(),
            source=source,
            version=version,
            schema_version=schema_version,
            trace_id=trace_id or _uuid7_hex(),
            causation_id=causation_id,
            environment=environment,
            payload=payload,
            metadata=metadata or {},
        )

    def assert_compatible(
        self,
        *,
        consumer_major: int = SCHEMA_MAJOR,
        consumer_minor: int = SCHEMA_MINOR,
    ) -> None:
        """Raise :class:`SchemaVersionError` if this envelope is incompatible.

        * Different MAJOR => breaking, hard-reject.
        * Producer MINOR > consumer MINOR => forward-incompatible, reject
          (consumer cannot safely parse fields added in a newer minor).
        * Producer MINOR <= consumer MINOR => accept (backwards-compatible).

        The caller is expected to route rejected envelopes to a DLQ.
        """
        major, minor, _ = _parse_semver(self.schema_version)
        if major != consumer_major:
            msg = (
                f"Incompatible envelope schema_version {self.schema_version}: "
                f"major {major} != consumer major {consumer_major} "
                f"(event_type={self.event_type}, event_id={self.event_id})"
            )
            raise SchemaVersionError(msg)
        if minor > consumer_minor:
            msg = (
                f"Forward-incompatible schema_version {self.schema_version}: "
                f"producer minor {minor} > consumer minor {consumer_minor} "
                f"(event_type={self.event_type}, event_id={self.event_id})"
            )
            raise SchemaVersionError(msg)
