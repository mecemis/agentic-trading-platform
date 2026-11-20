"""Feature-store interface (repository pattern).

Business logic depends on this Protocol, not on a concrete backend, so the pure
core can be unit-tested against the in-memory store while production uses
Postgres.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Protocol

from narrative_svc.models import Observation


class FeatureStore(Protocol):
    """Append-only, point-in-time store of Observations."""

    async def append(self, observations: Iterable[Observation]) -> int:
        """Persist observations; return the count of NEW logical rows."""
        ...

    async def latest(
        self, entity_type: str, entity_id: str, metric: str, as_of: datetime | None = None
    ) -> Observation | None:
        """Most recent observation with ``observed_at <= as_of`` (or overall)."""
        ...

    async def history(
        self,
        entity_type: str,
        entity_id: str,
        metric: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[Observation]:
        """Chronological series for one (entity, metric), oldest first."""
        ...

    async def entities(self, entity_type: str, as_of: datetime | None = None) -> list[str]:
        """Distinct entity ids of a type known as of a time."""
        ...
