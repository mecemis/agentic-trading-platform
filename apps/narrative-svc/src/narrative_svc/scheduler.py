"""Ingest scheduler -- runs the collection cycle inside the read API's process.

The read API only serves what the cycle materialized. Without a cycle the
narrative pages stay empty, so the service runs it itself: at start when the
last collection is older than the interval (or there is none), then once per
interval. A failed cycle is logged, reported in the status, and retried sooner.

Config (env, read at start):
* NARRATIVE_INGEST_ENABLED         default true
* NARRATIVE_INGEST_INTERVAL_HOURS  default 24 (a non-positive or unreadable
                                   value falls back to 24)
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from narrative_svc.store.snapshots import SnapshotStore
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

DEFAULT_INTERVAL = timedelta(hours=24)
#: How soon a failed cycle is tried again (never later than the interval).
RETRY_AFTER = timedelta(hours=1)
#: The view whose latest snapshot marks the last collection.
_MARKER_VIEW = "radar"
_TRUE = ("1", "true", "yes", "on")


@dataclass(frozen=True)
class IngestSettings:
    enabled: bool
    interval: timedelta


def ingest_settings_from_env(env: Mapping[str, str]) -> IngestSettings:
    """Whether to collect, and how often, from the environment."""
    enabled = env.get("NARRATIVE_INGEST_ENABLED", "true").strip().lower() in _TRUE
    try:
        hours = float(env.get("NARRATIVE_INGEST_INTERVAL_HOURS", "24"))
    except ValueError:
        hours = 0
    interval = timedelta(hours=hours) if hours > 0 else DEFAULT_INTERVAL
    return IngestSettings(enabled=enabled, interval=interval)


class IngestScheduler:
    """Runs ``run_cycle`` whenever the last collection is ``interval`` old."""

    def __init__(
        self,
        snapshots: SnapshotStore,
        run_cycle: Callable[[], Awaitable[None]],
        *,
        interval: timedelta = DEFAULT_INTERVAL,
        enabled: bool = True,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._snapshots = snapshots
        self._run_cycle = run_cycle
        self._interval = interval
        self.enabled = enabled
        self._now = now or (lambda: get_clock().now())
        self._running = False
        self._last_error: str | None = None

    async def last_collected_at(self) -> datetime | None:
        snapshot = await self._snapshots.latest(_MARKER_VIEW)
        return snapshot.generated_at if snapshot is not None else None

    async def seconds_until_due(self) -> float:
        last = await self.last_collected_at()
        if last is None:
            return 0.0
        return max(0.0, (last + self._interval - self._now()).total_seconds())

    def retry_seconds(self) -> float:
        return min(RETRY_AFTER, self._interval).total_seconds()

    async def tick(self) -> None:
        """Collect once if due; a failure is recorded, never raised."""
        if await self.seconds_until_due() > 0:
            return
        self._running = True
        try:
            await self._run_cycle()
            self._last_error = None
            logger.info("narrative_ingest_completed")
        except Exception as exc:  # noqa: BLE001 - keep the service up; report it instead
            self._last_error = str(exc) or type(exc).__name__
            logger.error("narrative_ingest_failed", error=self._last_error)
        finally:
            self._running = False

    async def run_forever(self) -> None:
        """Tick, then sleep until the next collection is due (or the retry)."""
        while True:
            await self.tick()
            wait = self.retry_seconds() if self._last_error else await self.seconds_until_due()
            await asyncio.sleep(max(wait, 1.0))

    async def status(self) -> dict[str, Any]:
        last = await self.last_collected_at()
        return {
            "enabled": self.enabled,
            "interval_hours": self._interval.total_seconds() / 3600,
            "running": self._running,
            "last_collected_at": last.isoformat() if last is not None else None,
            "last_error": self._last_error,
        }
