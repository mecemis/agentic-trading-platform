"""In-memory feature store for tests and local development.

Collapses re-ingested snapshots on the natural key, keeping the most recently
ingested value (so a correction supersedes an earlier reading at the same
observed_at). The Postgres backend will instead keep all rows append-only and
resolve latest-ingested at read time.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from narrative_svc.models import NaturalKey, Observation


class InMemoryFeatureStore:
    def __init__(self) -> None:
        self._by_key: dict[NaturalKey, Observation] = {}

    async def append(self, observations: Iterable[Observation]) -> int:
        new = 0
        for obs in observations:
            existing = self._by_key.get(obs.natural_key)
            if existing is None:
                self._by_key[obs.natural_key] = obs
                new += 1
            elif obs.ingested_at > existing.ingested_at:
                self._by_key[obs.natural_key] = obs  # correction supersedes
        return new

    def _series(self, entity_type: str, entity_id: str, metric: str) -> list[Observation]:
        return sorted(
            (
                o
                for o in self._by_key.values()
                if o.entity_type == entity_type and o.entity_id == entity_id and o.metric == metric
            ),
            key=lambda o: o.observed_at,
        )

    async def latest(
        self, entity_type: str, entity_id: str, metric: str, as_of: datetime | None = None
    ) -> Observation | None:
        series = self._series(entity_type, entity_id, metric)
        if as_of is not None:
            series = [o for o in series if o.observed_at <= as_of]
        return series[-1] if series else None

    async def history(
        self,
        entity_type: str,
        entity_id: str,
        metric: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[Observation]:
        series = self._series(entity_type, entity_id, metric)
        if since is not None:
            series = [o for o in series if o.observed_at >= since]
        if until is not None:
            series = [o for o in series if o.observed_at <= until]
        return series

    async def entities(self, entity_type: str, as_of: datetime | None = None) -> list[str]:
        ids: list[str] = []
        seen: set[str] = set()
        for o in self._by_key.values():
            if o.entity_type != entity_type:
                continue
            if as_of is not None and o.observed_at > as_of:
                continue
            if o.entity_id not in seen:
                seen.add(o.entity_id)
                ids.append(o.entity_id)
        return ids
