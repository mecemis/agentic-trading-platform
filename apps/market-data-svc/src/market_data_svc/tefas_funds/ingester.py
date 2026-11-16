"""Keeps the fund tables current, and fills the five years behind them once.

The backfill and the daily cycle are the same code path with different ranges,
because the monthly call is the only way to read this feed either way. What
separates them is which months are worth asking for: a settled month cannot
change and costs 27 seconds and 10 MB to re-read, so it is asked for once. The
current month is re-read every cycle, since it grows a session a day.

"Settled" is decided on session count rather than on the calendar. A month whose
rows were fetched mid-run, or during an outage, is short — and a month that
merely looks present is exactly the failure a row count catches and a date
comparison does not.
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

from market_data_svc.tefas_funds import analytics_service, forecast_service, repository
from market_data_svc.tefas_funds.client import (
    HISTORY_YEARS,
    TefasClient,
    TefasFault,
    calendar_month_windows,
)
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

#: Trailing months the benchmark snapshots cover, one per period the return
#: table compares against. Each is a separate call, which is why they are
#: enumerated rather than derived: the deposit rate is simply ABSENT for 36 and
#: 60 — the row does not come back at all — so the longer windows have no cash
#: comparison and must show that rather than a zero.
BENCHMARK_PERIOD_MONTHS = (1, 3, 6, 12, 36, 60)


#: A month with at least this many stored sessions is treated as complete.
#: Turkish markets run about 19-22 sessions a month; 18 leaves room for a
#: holiday-heavy month without re-reading a settled one every cycle.
_SETTLED_SESSIONS = 18

#: Consecutive empty months that mean the walk has passed the feed's horizon.
#: More than one, because a single empty month could be a throttle that slipped
#: through the client's retries rather than the edge of history.
_EMPTY_MONTHS_BEFORE_STOP = 3


class TefasFundIngester:
    """Daily refresh, plus a one-time walk back over the available history."""

    def __init__(
        self,
        *,
        client: TefasClient | None = None,
        interval_s: float = 21_600.0,
        backfill_years: int = HISTORY_YEARS,
        backfill_enabled: bool = True,
        month_pace_s: float = 5.0,
    ) -> None:
        self._client = client or TefasClient()
        self._interval_s = interval_s
        self._backfill_years = backfill_years
        self._backfill_enabled = backfill_enabled
        #: Space between monthly calls. The feed throttles, and a backfill is
        #: sixty of the largest request it serves.
        self._month_pace_s = month_pace_s
        self._task: asyncio.Task[None] | None = None
        self._running = False
        #: Set after the first completed cycle, so a view can wait for data
        #: rather than render an empty page and look broken.
        self.ready = asyncio.Event()

    async def start(self) -> None:
        if self._running:
            logger.warning("tefas_fund_ingester_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="tefas-fund-ingester")
        logger.info("tefas_fund_ingester_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("tefas_fund_ingester_stopped")

    async def _loop(self) -> None:
        backfilled = not self._backfill_enabled
        while self._running:
            try:
                await self.refresh_current_month()
                await self.refresh_returns()
                await self.refresh_benchmarks()
                # Measured last, and only on what is already stored: the trend,
                # risk and flow figures all read the daily table, so running
                # them before the ingest would describe yesterday.
                await self.rebuild_analytics()
                # Settle any forward call that has come due. On the cycle rather
                # than on request: a call comes due on a date nobody is watching,
                # and a hit rate that only updated when the page was opened would
                # depend on when it was looked at.
                await self.score_forecasts()
                self.ready.set()
                if not backfilled:
                    # After the current month, so the page has something to
                    # show while five years of history walks in behind it.
                    await self.backfill()
                    backfilled = True
                    # The first pass measured a month; this one has the years.
                    await self.rebuild_analytics()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("tefas_fund_cycle_failed", error=str(exc))
            await asyncio.sleep(self._interval_s)

    async def refresh_current_month(self) -> int:
        """Re-read the month in progress. Cheap correctness: it grows daily."""
        today = get_clock().now().date()
        first = today.replace(day=1)
        return await self._ingest_month(first, today)

    async def _ingest_month(self, first: date, last: date) -> int:
        rows = await self._client.fetch_month(first, last)
        if not rows:
            logger.info("tefas_month_empty", first=first.isoformat(), last=last.isoformat())
            return 0
        now = get_clock().now()
        async with get_session() as session:
            written = await repository.upsert_daily(session, rows, now=now)
        logger.info(
            "tefas_month_stored",
            month=first.strftime("%Y-%m"),
            rows=written,
            funds=len({r.fon_kodu for r in rows}),
        )
        return written

    async def backfill(self) -> dict[str, Any]:
        """Walk back over the history, skipping months already settled.

        The horizon rolls at about five years and the feed answers an
        out-of-range month with an empty list rather than an error, so the walk
        simply stops paying for months that come back empty rather than trying
        to know where the edge is.
        """
        today = get_clock().now().date()
        start = date(today.year - self._backfill_years, today.month, 1)
        async with get_session() as session:
            stored = await repository.stored_months(session)

        windows = calendar_month_windows(start, today)
        pending = [
            (first, last)
            for first, last in windows
            # The current month is refreshed by its own step every cycle.
            if first != today.replace(day=1) and stored.get(first, 0) < _SETTLED_SESSIONS
        ]
        logger.info(
            "tefas_backfill_started", months_total=len(windows), months_pending=len(pending), since=start.isoformat()
        )

        written = 0
        months_done = 0
        consecutive_empty = 0
        # Newest first: the recent past is what every view reads, so an
        # interrupted backfill leaves the useful end filled rather than the far
        # end nobody has asked for yet. It also puts the horizon's empty months
        # last, where a run of them means the walk has gone past the edge.
        for first, last in reversed(pending):
            try:
                rows = await self._ingest_month(first, last)
            except TefasFault as exc:
                logger.warning("tefas_backfill_month_failed", month=first.strftime("%Y-%m"), error=str(exc))
                continue
            months_done += 1
            written += rows
            consecutive_empty = 0 if rows else consecutive_empty + 1
            if consecutive_empty >= _EMPTY_MONTHS_BEFORE_STOP:
                logger.info("tefas_backfill_reached_horizon", month=first.strftime("%Y-%m"))
                break
            await asyncio.sleep(self._month_pace_s)

        logger.info("tefas_backfill_finished", rows=written, months_read=months_done, months_pending=len(pending))
        return {"rows": written, "months_read": months_done, "months_pending": len(pending)}

    async def refresh_returns(self) -> int:
        """Today's period-return snapshot, and the founder attribution with it.

        Founders are resolved by asking the returns endpoint once per portfolio
        company — about sixty small calls. It is the only endpoint that honours
        ``kurucuKodu``; the daily one accepts the parameter and ignores it,
        which is worth knowing before trusting a filtered result from it.
        """
        rows = await self._client.fetch_returns()
        if not rows:
            logger.warning("tefas_returns_empty")
            return 0
        now = get_clock().now()
        as_of = now.date()
        async with get_session() as session:
            written = await repository.upsert_returns(session, rows, as_of=as_of, now=now)
        logger.info(
            "tefas_returns_stored",
            funds=written,
            without_1y=sum(1 for r in rows if r.getiri_1y is None),
            without_5y=sum(1 for r in rows if r.getiri_5y is None),
        )
        async with get_session() as session:
            unattributed = await repository.unattributed_fund_count(session)
        if unattributed:
            await self._refresh_founders(now=now)
        else:
            logger.info("tefas_founders_skipped", reason="all_attributed")
        return written

    async def _refresh_founders(self, *, now: Any) -> int:
        """Attribute every fund to its portfolio company.

        Runs only when something is unattributed: it is sixty-two sequential
        calls, and the client paces them, so a cycle that re-ran it for nothing
        would spend two minutes proving the answer had not changed.
        """
        founders = await self._client.fetch_founders()
        attributed = 0
        for kurucu_kodu, kurucu_unvan in founders:
            try:
                rows = await self._client.fetch_returns(kurucu_kodu=kurucu_kodu)
            except TefasFault as exc:
                logger.warning("tefas_founder_fetch_failed", kurucu=kurucu_kodu, error=str(exc))
                continue
            if not rows:
                continue
            async with get_session() as session:
                attributed += await repository.set_founder(
                    session,
                    fund_codes=[r.fon_kodu for r in rows],
                    kurucu_kodu=kurucu_kodu,
                    kurucu_unvan=kurucu_unvan,
                    now=now,
                )
        logger.info("tefas_founders_attributed", founders=len(founders), funds=attributed)
        return attributed

    async def refresh_benchmarks(self) -> int:
        """Store the yardsticks once per period, not once per fund.

        The endpoint needs a fund code but the yardstick values do not depend on
        it — verified across two funds, identical to six decimals. So the
        largest fund by portfolio size stands in as the reference, and if none
        is stored yet the call is skipped rather than guessed at.
        """
        async with get_session() as session:
            universe = await repository.fetch_universe(session, tefas_only=True, limit=1)
        if not universe:
            logger.info("tefas_benchmarks_skipped", reason="no_reference_fund")
            return 0
        reference = str(universe[0]["fon_kodu"])
        now = get_clock().now()
        written = 0
        for periyod in BENCHMARK_PERIOD_MONTHS:
            try:
                rows = await self._client.fetch_benchmarks(reference_fund=reference, periyod=periyod)
            except TefasFault as exc:
                logger.warning("tefas_benchmarks_failed", periyod=periyod, error=str(exc))
                continue
            if not rows:
                logger.warning("tefas_benchmarks_empty", reference=reference, periyod=periyod)
                continue
            async with get_session() as session:
                written += await repository.upsert_benchmarks(session, rows, as_of=now.date(), periyod=periyod, now=now)
        logger.info("tefas_benchmarks_stored", rows=written, periods=len(BENCHMARK_PERIOD_MONTHS), reference=reference)
        return written

    async def rebuild_analytics(self) -> dict[str, Any]:
        """Re-derive trend, risk, flow and peer standing from the stored series."""
        now = get_clock().now()
        return await analytics_service.rebuild(as_of=now.date(), now=now)

    async def score_forecasts(self) -> dict[str, Any]:
        """Judge the AI forward calls whose horizon has run out."""
        now = get_clock().now()
        return await forecast_service.score_due(today=now.date(), now=now)
