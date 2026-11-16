"""Building the regime row on a schedule.

Daily, and after the value screen: breadth and the market's earnings yield are
read from that day's ranking, so a regime row built first would describe
yesterday's market with today's date. The worker sleeps a short lead before its
first cycle for exactly that reason — the screen's own worker is starting at the
same moment.
"""

from __future__ import annotations

import asyncio

from market_data_svc.bist.client import BistClient
from market_data_svc.market_regime import builder
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

MARKETS = ("bist", "us")

#: Head start given to the value screen on a cold process. Breadth and market
#: valuation come from its output, and a regime row built before it exists would
#: report "not measurable" for two of its three inputs.
STARTUP_LEAD_S = 120.0


class MarketRegimeWorker:
    """Periodic trend, breadth, valuation and risk-budget read."""

    def __init__(
        self,
        *,
        client: BistClient,
        interval_s: float = 86_400.0,
        startup_lead_s: float = STARTUP_LEAD_S,
    ) -> None:
        self._client = client
        self._interval_s = interval_s
        self._startup_lead_s = startup_lead_s
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self.ready = asyncio.Event()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="market-regime")
        logger.info("market_regime_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("market_regime_stopped")

    async def _loop(self) -> None:
        await asyncio.sleep(self._startup_lead_s)
        while self._running:
            try:
                await self.run_once()
                self.ready.set()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("market_regime_cycle_failed", error=str(exc))
            await asyncio.sleep(self._interval_s)

    async def run_once(self) -> dict[str, str]:
        now = get_clock().now()
        as_of = now.date()
        out: dict[str, str] = {}
        for market in MARKETS:
            # A market that fails must not stop the other: they share no inputs.
            try:
                async with get_session() as session:
                    row = await builder.build(
                        session,
                        market=market,
                        as_of=as_of,
                        now=now,
                        client=self._client if market == "bist" else None,
                    )
                out[market] = str(row["trend"])
            except Exception as exc:  # noqa: BLE001
                logger.warning("market_regime_market_failed", market=market, error=str(exc))
                out[market] = "failed"
        return out
