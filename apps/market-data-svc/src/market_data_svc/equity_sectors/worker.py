"""Daily cycle: refresh the universe, then re-render the views.

Ordering is the whole design here, and it is the ordering the equity squeeze
lane had to learn twice: the universe must exist before bars can be fetched for
it, and bars must exist before anything can be scored against them. So the
universe refresh runs first and unconditionally, the first view build waits for
the hydrator's first completed cycle, and every wait is bounded and logged so a
dead feed delays the surface rather than silently emptying it.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from typing import Any

from market_data_svc.equity_sectors import repository, service
from market_data_svc.equity_sectors.nasdaq import NasdaqScreenerClient
from market_data_svc.equity_sectors.sectors import TRACKED_ETFS
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)


class EquitySectorWorker:
    """Keeps ``equity_universe`` and the rendered sector views current."""

    def __init__(
        self,
        *,
        screener: NasdaqScreenerClient | None = None,
        bars_ready: asyncio.Event | None = None,
        bars_ready_timeout_s: float = 1_800.0,
        interval_s: float = 21_600.0,
        snapshot_retention_days: float = 30.0,
    ) -> None:
        self._screener = screener or NasdaqScreenerClient()
        #: The adjusted-bar hydrator's first-cycle signal. None when no hydrator
        #: runs (no Alpaca keys); the build then proceeds and reports an empty
        #: view rather than waiting on a signal that never arrives.
        self._bars_ready = bars_ready
        self._bars_ready_timeout_s = bars_ready_timeout_s
        self._interval_s = interval_s
        #: Snapshots are a cache of a derivation, not evidence — the inputs are
        #: all still on disk — so unlike the squeeze forecasts they expire.
        self._snapshot_retention = timedelta(days=snapshot_retention_days)
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        if self._running:
            logger.warning("equity_sector_worker_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="equity-sector-worker")
        logger.info("equity_sector_worker_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("equity_sector_worker_stopped")

    async def _loop(self) -> None:
        awaited_bars = False
        while self._running:
            try:
                await self.refresh_universe()
                if not awaited_bars:
                    await self._await_bars()
                    awaited_bars = True
                await self.rebuild_views()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("equity_sector_cycle_failed", error=str(exc))
            await asyncio.sleep(self._interval_s)

    async def _await_bars(self) -> None:
        if self._bars_ready is None:
            return
        try:
            await asyncio.wait_for(self._bars_ready.wait(), timeout=self._bars_ready_timeout_s)
        except TimeoutError:
            logger.warning("equity_sector_bars_wait_timeout", waited_s=self._bars_ready_timeout_s)

    async def refresh_universe(self) -> int:
        """Re-fetch the investable set. Runs first so the hydrator has a list."""
        now = get_clock().now()
        rows = await self._screener.fetch_universe()
        async with get_session() as session:
            written = await repository.upsert_universe(session, rows, now=now)
            await repository.upsert_etf_rows(session, list(TRACKED_ETFS), now=now)
        with_sector = sum(1 for r in rows if r.sector_key)
        logger.info(
            "equity_universe_refreshed",
            symbols=written,
            with_sector=with_sector,
            unmapped=written - with_sector,
        )
        return written

    async def rebuild_views(self) -> dict[str, Any]:
        """Re-render every view and persist it. Returns per-view row counts."""
        now = get_clock().now()
        async with get_session() as session:
            views = await service.build_views(session, now=now)
            for view_key, payload in views.items():
                await repository.write_snapshot(
                    session,
                    view_key=view_key,
                    generated_at=now,
                    payload=json.dumps(payload, default=str),
                )
            await repository.prune_snapshots(session, before=now - self._snapshot_retention)

        sectors = (views.get(service.SECTORS_VIEW_KEY) or {}).get("count", 0)
        companies = sum(
            (payload.get("count") or 0) for key, payload in views.items() if key != service.SECTORS_VIEW_KEY
        )
        logger.info("equity_sector_views_rebuilt", views=len(views), sectors=sectors, companies=companies)
        return {"views": len(views), "sectors": sectors, "companies": companies}


async def universe_symbols() -> list[str]:
    """Symbols the bar hydrator should keep current: the whole investable set."""
    async with get_session() as session:
        rows = await repository.fetch_universe(session, include_etfs=False)
    return [str(r["symbol"]) for r in rows]
