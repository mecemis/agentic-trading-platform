"""Keeping SEC company facts current after the bulk load.

The 1.4 GB archive is a one-shot; re-downloading it nightly to learn about a few
dozen filings would be absurd. So the recurring path is driven by SEC's own
daily form index: it names every CIK that filed that day, and a company's facts
change only when it files.

That signal is better than the alternatives for a reason worth stating. Driving
off the earnings calendar would miss restatements and every 10-K/10-Q that is
not an earnings event; driving off ``frames`` would find changed values but not
the ``filed`` dates that make them usable point-in-time. The filing index misses
nothing and costs one request a day plus one per filer that actually reported.

**A missing index answers 403, not 404**, and a weekend answers the same way as
this morning before SEC's nightly build. All of them mean "nothing to read yet",
none of them mean "blocked" — there are no credentials to be wrong.

The walk covers a trailing window rather than only yesterday, so a cycle that
failed, a service that was down, or a deploy that landed mid-afternoon does not
leave a permanent hole. Re-reading a day already seen is free: the facts upsert
on their identity.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

from market_data_svc.us_fundamentals import repository
from market_data_svc.us_fundamentals.sec import SecClient, SecFault
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

#: Days of filing index re-read each cycle. Covers a long weekend plus a failed
#: cycle without making the walk expensive.
DEFAULT_LOOKBACK_DAYS = 5

#: Ceiling on companies refreshed per cycle. A heavy filing day names a few
#: hundred tracked companies; the cap keeps one cycle bounded and the rest are
#: picked up by the next, because the lookback window still covers them.
DEFAULT_COMPANY_BUDGET = 250


class UsFundamentalsIngester:
    """Daily filing index -> company facts for the tracked universe."""

    def __init__(
        self,
        *,
        client: SecClient,
        interval_s: float = 21_600.0,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
        company_budget: int = DEFAULT_COMPANY_BUDGET,
        ticker_refresh_days: int = 7,
    ) -> None:
        self._client = client
        self._interval_s = interval_s
        self._lookback_days = lookback_days
        self._company_budget = company_budget
        self._ticker_refresh_days = ticker_refresh_days
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self._tickers_refreshed_on: date | None = None
        self.ready = asyncio.Event()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="us-fundamentals")
        logger.info("us_fundamentals_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("us_fundamentals_stopped")

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.refresh_ticker_map()
                await self.refresh_recent_filers()
                self.ready.set()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("us_fundamentals_cycle_failed", error=str(exc))
            await asyncio.sleep(self._interval_s)

    async def refresh_ticker_map(self, *, force: bool = False) -> int:
        """Symbol to CIK. New listings appear here before they file anything."""
        today = get_clock().now().date()
        if not force and self._tickers_refreshed_on is not None:
            if (today - self._tickers_refreshed_on).days < self._ticker_refresh_days:
                return 0
        mapping = await self._client.fetch_ticker_map()
        now = get_clock().now()
        async with get_session() as session:
            written = await repository.upsert_ticker_map(session, mapping, now=now)
        self._tickers_refreshed_on = today
        return written

    async def refresh_recent_filers(self) -> dict[str, Any]:
        """Re-read facts for tracked companies that filed in the last few days."""
        now = get_clock().now()
        today = now.date()

        async with get_session() as session:
            covered = await repository.covered_symbols(session)
        if not covered:
            return {"days": 0, "filers": 0, "companies": 0, "facts": 0}
        tracked = {cik for _symbol, cik in covered}

        days_read = 0
        filers: list[int] = []
        seen: set[int] = set()
        for offset in range(1, self._lookback_days + 1):
            day = today - timedelta(days=offset)
            try:
                ciks = await self._client.fetch_filers_on(day)
            except SecFault as exc:
                logger.warning("sec_daily_index_failed", day=str(day), error=str(exc))
                continue
            if ciks is None:
                # Weekend, holiday, or not built yet. Not an error.
                continue
            days_read += 1
            for cik in ciks:
                if cik in tracked and cik not in seen:
                    seen.add(cik)
                    filers.append(cik)

        budgeted = filers[: self._company_budget]
        facts_written = 0
        for cik in budgeted:
            try:
                facts = await self._client.fetch_company_facts(cik)
            except SecFault as exc:
                logger.warning("sec_company_facts_failed", cik=cik, error=str(exc))
                continue
            if not facts:
                continue
            async with get_session() as session:
                facts_written += await repository.upsert_facts(session, facts, now=now)

        logger.info(
            "us_fundamentals_refreshed",
            days=days_read,
            filers=len(filers),
            companies=len(budgeted),
            facts=facts_written,
        )
        return {"days": days_read, "filers": len(filers), "companies": len(budgeted), "facts": facts_written}
