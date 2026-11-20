"""Ingest runner -- one monitoring cycle.

adapters.fetch -> store.append -> tracker.snapshot -> dashboard radar.
Fail-soft per adapter: a single broken source is logged and skipped so the rest
of the cycle still lands. No trading, no execution — read-only intelligence.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from narrative_svc.adapters.base import SourceAdapter
from narrative_svc.narrative.tracker import NarrativeTracker
from narrative_svc.output import build_narrative_radar
from narrative_svc.store.base import FeatureStore
from platform_observability import get_logger

logger = get_logger(__name__)


class IngestRunner:
    def __init__(self, store: FeatureStore, adapters: list[SourceAdapter], *, momentum_window: int = 1) -> None:
        self._store = store
        self._adapters = adapters
        self._window = momentum_window

    async def ingest(self, now: datetime) -> int:
        """Fetch from every adapter and append; return count of new rows."""
        total = 0
        for adapter in self._adapters:
            try:
                observations = await adapter.fetch(now)
                new_rows = await self._store.append(observations)
                total += new_rows
                logger.info(
                    "adapter_ingested",
                    adapter=adapter.name,
                    observations=len(observations),
                    new_rows=new_rows,
                )
            except Exception as exc:  # noqa: BLE001 - fail-soft monitoring cycle
                logger.error("adapter_failed", adapter=adapter.name, error=str(exc))
        return total

    async def run_once(self, now: datetime) -> dict[str, Any]:
        await self.ingest(now)
        snapshots = await NarrativeTracker(self._store, momentum_window=self._window).snapshot(now)
        return build_narrative_radar(snapshots, generated_at=now)
