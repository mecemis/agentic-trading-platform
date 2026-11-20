"""Canonical point-in-time records.

``Observation`` is the single, narrow, source-agnostic fact the whole module is
built on. Any adapter emits Observations; the store appends them; everything
downstream reads them. Bitemporal: ``observed_at`` = when the world produced the
value, ``ingested_at`` = when we recorded it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

NaturalKey = tuple[str, str, str, str, datetime]


class Observation(BaseModel):
    """One (source, entity, metric) value at a point in time."""

    model_config = ConfigDict(frozen=True)

    source: str
    entity_type: str  # "narrative" | "token" | "protocol"
    entity_id: str  # canonical id, e.g. "ai-agents" or "ethereum"
    metric: str  # "market_cap" | "volume_24h" | "tvl" | "mention_count" | ...
    value: float
    observed_at: datetime
    ingested_at: datetime
    meta: dict[str, Any] = Field(default_factory=dict)

    @property
    def natural_key(self) -> NaturalKey:
        """Idempotency key — the same snapshot re-ingested collapses to one row."""
        return (self.source, self.entity_type, self.entity_id, self.metric, self.observed_at)
