"""Periodic pull of both FINRA short-side feeds.

Cadence is set by the data, not by taste: short interest is published twice a
month and Reg SHO once a session, so this runs a few times a day and is mostly a
no-op. Everything it writes is an upsert, so a repeated cycle costs nothing and
a revised file overwrites what it corrects.

Fail-soft throughout. A FINRA outage must not take the service down or stop the
crypto scan — it degrades the equity scan to whatever was last stored, which is
visible on the surface as an ageing settlement date rather than as silence.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta

from market_data_svc.equity_short import repository
from market_data_svc.equity_short.finra import FinraClient
from platform_config import get_clock
from platform_config.database import get_session
from platform_models import get_calendar
from platform_observability import get_logger

logger = get_logger(__name__)


class EquityShortIngester:
    """Keeps ``equity_short_interest`` and ``equity_short_volume`` current."""

    def __init__(
        self,
        *,
        client: FinraClient | None = None,
        interval_s: float = 21_600.0,
        short_interest_lookback_days: int = 45,
        short_volume_lookback_days: int = 60,
        short_volume_retention_days: int = 400,
        min_days_to_cover: float = 2.0,
        min_avg_daily_volume: int = 300_000,
        max_sessions_per_cycle: int = 15,
    ) -> None:
        self._client = client or FinraClient()
        self._interval_s = interval_s
        # Wider than one settlement period so a cold start, or a cycle missed
        # over a long outage, still picks up the settlement it skipped.
        self._si_lookback = short_interest_lookback_days
        self._sv_lookback = short_volume_lookback_days
        self._sv_retention = short_volume_retention_days
        self._min_days_to_cover = min_days_to_cover
        self._min_avg_daily_volume = min_avg_daily_volume
        self._max_sessions = max_sessions_per_cycle
        #: Sessions FINRA had no file for. Remembered so a holiday is not
        #: re-requested every cycle for the rest of the process's life.
        self._absent_sessions: set[date] = set()
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        if self._running:
            logger.warning("equity_short_ingester_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="equity-short-ingester")
        logger.info("equity_short_ingester_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("equity_short_ingester_stopped")

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — a feed outage must not kill the loop
                logger.warning("equity_short_ingest_cycle_failed", error=str(exc))
            await asyncio.sleep(self._interval_s)

    async def run_once(self) -> dict[str, int]:
        """One full cycle. Returns row counts for the log and for tests."""
        now = get_clock().now()
        interest_rows = await self._ingest_short_interest(now)
        volume_rows, sessions = await self._ingest_short_volume(now)
        logger.info(
            "equity_short_ingest_cycle",
            short_interest_rows=interest_rows,
            short_volume_rows=volume_rows,
            sessions=sessions,
        )
        return {
            "short_interest_rows": interest_rows,
            "short_volume_rows": volume_rows,
            "sessions": sessions,
        }

    async def _ingest_short_interest(self, now: datetime) -> int:
        today = now.date()
        rows = await self._client.fetch_short_interest(
            start=today - timedelta(days=self._si_lookback),
            end=today,
            min_days_to_cover=self._min_days_to_cover,
            min_avg_daily_volume=self._min_avg_daily_volume,
        )
        if not rows:
            return 0
        async with get_session() as session:
            return await repository.upsert_short_interest(session, rows, now=now)

    async def _ingest_short_volume(self, now: datetime) -> tuple[int, int]:
        """Fetch every trading session in the window we do not already hold.

        Bounded per cycle (``max_sessions_per_cycle``): a cold start would
        otherwise download two months of files in one burst, and the scan only
        needs the trailing window to be complete, not instantly.
        """
        calendar = get_calendar("alpaca")
        today = now.date()
        since = today - timedelta(days=self._sv_lookback)

        async with get_session() as session:
            stored = await repository.stored_volume_dates(session, since=since)

        wanted: list[date] = []
        cursor = today
        while cursor >= since and len(wanted) < self._max_sessions:
            if cursor not in stored and cursor not in self._absent_sessions and calendar.is_trading_day(cursor):
                wanted.append(cursor)
            cursor -= timedelta(days=1)

        written = 0
        fetched_sessions = 0
        for trade_date in wanted:
            try:
                rows = await self._client.fetch_short_volume(trade_date)
            except Exception as exc:  # noqa: BLE001 — one bad day must not stop the rest
                logger.warning("equity_short_volume_fetch_failed", trade_date=trade_date.isoformat(), error=str(exc))
                continue
            if not rows:
                # Today's file simply may not exist yet; older ones never will.
                # Only the settled past is remembered as absent, so today is
                # retried next cycle rather than written off.
                if trade_date < today:
                    self._absent_sessions.add(trade_date)
                continue
            async with get_session() as session:
                written += await repository.upsert_short_volume(session, rows, now=now)
            fetched_sessions += 1

        if fetched_sessions:
            async with get_session() as session:
                await repository.prune_short_volume(session, before=today - timedelta(days=self._sv_retention))
        return written, fetched_sessions
