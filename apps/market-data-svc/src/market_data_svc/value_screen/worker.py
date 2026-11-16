"""Running the screen on a schedule.

Daily, and dated: each run writes a row per company under its own ``as_of``, so
the store accumulates a record of what the screen said rather than a single
mutable snapshot. That record is what V6 will score forecasts against, and it is
what makes a methodology change visible as a change in the series instead of a
silent rewrite of the past.

The run is cheap — the expensive parts (statements, prices, derived metrics) are
already stored — so there is no incremental path and no reason for one.
"""

from __future__ import annotations

import asyncio

from market_data_svc.value_screen import builder, scorer
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

MARKETS = ("bist", "us")


class ValueScreenWorker:
    """Periodic scoring of both markets."""

    def __init__(self, *, interval_s: float = 86_400.0) -> None:
        self._interval_s = interval_s
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self.ready = asyncio.Event()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="value-screen")
        logger.info("value_screen_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("value_screen_stopped")

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.run_once()
                self.ready.set()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("value_screen_cycle_failed", error=str(exc))
            await asyncio.sleep(self._interval_s)

    async def run_once(self) -> dict[str, int]:
        now = get_clock().now()
        as_of = now.date()
        written: dict[str, int] = {}
        for market in MARKETS:
            # A market that fails must not stop the other: they share no inputs.
            try:
                async with get_session() as session:
                    written[market] = await builder.run(session, market=market, as_of=as_of, now=now)
            except Exception as exc:  # noqa: BLE001
                logger.warning("value_screen_market_failed", market=market, error=str(exc))
                written[market] = 0

            # Warm the scorecard for the ranking just published, so the first
            # reader does not pay for it. A failure here costs a slow first read
            # and nothing else.
            try:
                async with get_session() as session:
                    await scorer.report(session, market=market, use_cache=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("value_scorecard_warm_failed", market=market, error=str(exc))
        return written
