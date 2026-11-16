"""Keeping the derived layer in step with the two raw statement stores.

A rebuild is cheap relative to how often the inputs change — statements move
four times a year — so the worker simply recomputes everything on a slow cycle
rather than tracking which companies changed. That also means a change to the
mapping or the derivation reaches the table on the next cycle without anyone
remembering to trigger anything, which is the point of keeping the raw stores
verbatim.

The first cycle waits for nothing: an empty derived table is the state a fresh
deploy is in, and a screen reading it gets an honest empty answer rather than a
stale one.
"""

from __future__ import annotations

import asyncio

from market_data_svc.fundamental_metrics import builder
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)


class FundamentalMetricsWorker:
    """Periodic rebuild of ``equity_fundamentals_ltm`` and series integrity."""

    def __init__(self, *, interval_s: float = 43_200.0) -> None:
        self._interval_s = interval_s
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self.ready = asyncio.Event()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="fundamental-metrics")
        logger.info("fundamental_metrics_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("fundamental_metrics_stopped")

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.rebuild()
                self.ready.set()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("fundamental_metrics_cycle_failed", error=str(exc))
            await asyncio.sleep(self._interval_s)

    async def rebuild(self) -> dict[str, int]:
        now = get_clock().now()
        async with get_session() as session:
            bist = await builder.rebuild_bist(session, now=now)
        async with get_session() as session:
            us = await builder.rebuild_us(session, now=now)
        async with get_session() as session:
            integrity = await builder.rebuild_integrity(session, now=now)
        return {"bist": bist, "us": us, "integrity": integrity}
