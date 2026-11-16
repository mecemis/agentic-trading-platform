"""Refitting the factor betas on a schedule.

Daily, and AFTER the BIST price ingest: the fit runs on closes through today, so
a pass that runs first measures yesterday's market and stamps it with today's
date — the betas would be right and the label would be wrong, which is worse
than being late.

The currency is fetched first and separately. If the ECB feed is down, the
existing stored series is still good for everything but the last day or two, and
refusing to refit the whole market over one missing exchange rate would be a
worse outcome than a slightly short window. So a currency failure is logged and
the fit proceeds; an EMPTY currency series, which is a different thing, still
raises out of the builder.
"""

from __future__ import annotations

import asyncio

from market_data_svc.macro_attribution import builder
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

#: Head start given to the price ingest on a cold process, for the reason in the
#: module docstring. Longer than the regime worker's because this one depends on
#: the SHARE history rather than on the screen's output.
STARTUP_LEAD_S = 180.0


class MacroAttributionWorker:
    """Periodic refit of every BIST company's factor sensitivities."""

    def __init__(self, *, interval_s: float = 86_400.0, startup_lead_s: float = STARTUP_LEAD_S) -> None:
        self._interval_s = interval_s
        self._startup_lead_s = startup_lead_s
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self.ready = asyncio.Event()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="macro-attribution")
        logger.info("macro_attribution_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("macro_attribution_stopped")

    async def _loop(self) -> None:
        await asyncio.sleep(self._startup_lead_s)
        while self._running:
            try:
                await self.run_once()
                self.ready.set()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("macro_attribution_cycle_failed", error=str(exc))
            await asyncio.sleep(self._interval_s)

    async def run_once(self) -> dict[str, int]:
        now = get_clock().now()
        async with get_session() as session:
            try:
                await builder.ingest_currency(session, now=now)
            except Exception as exc:  # noqa: BLE001 — see the module docstring
                logger.warning("macro_attribution_currency_failed", error=str(exc))
            summary = await builder.rebuild(session, as_of=now.date(), now=now)
        return {"fitted": int(summary["fitted"]), "symbols": int(summary.get("symbols", 0))}
