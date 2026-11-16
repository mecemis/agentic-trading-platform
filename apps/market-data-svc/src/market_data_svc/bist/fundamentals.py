"""Keeping company statements and sectors current.

Split from :mod:`market_data_svc.bist.ingester` because the cadences have
nothing in common. Prices move every session; a balance sheet moves four times a
year, and its history — nine years times 628 companies — is a one-shot walk that
belongs in a script, not in a service loop that restarts on every deploy.

So this class does the bounded, recurring part:

* **Sectors**, one request for the whole market, refreshed rarely. KAP
  reorganises its sector tree on the scale of years.
* **Statement groups**, probed once per company and remembered. Three requests
  per company in the worst case, and only for companies never probed.
* **The current and prior fiscal year**, re-read every cycle. Current because
  the year is still being reported into; prior because restatements land late
  and an overwrite is the only thing that fixes a figure that changed.

Years before that are left to ``scripts/backfill_bist_financials.py``. They do
not change, and re-reading nine years of unchanging statements every hour would
spend 5,600 requests to learn nothing.
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

from market_data_svc.bist import repository
from market_data_svc.bist.client import BistClient, BistFault
from market_data_svc.bist.financials import PERIODS
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

#: The earliest fiscal year the lane keeps. Statements reach further back, but
#: the price series starts in 2021 and a fundamental with no price to divide it
#: by ranks nothing. Three years of lead-in covers growth and trend terms.
DEFAULT_FIRST_YEAR = 2018

#: Companies probed per cycle. The probe is up to three requests a head at a
#: quarter-second pace, so a full first pass over 628 names spreads across a few
#: cycles rather than stalling one.
PROBE_BUDGET = 40


class BistFundamentalsIngester:
    """Sectors, statement groups, and the two fiscal years that still move."""

    def __init__(
        self,
        *,
        client: BistClient,
        interval_s: float = 21_600.0,
        sector_refresh_days: int = 30,
        probe_budget: int = PROBE_BUDGET,
    ) -> None:
        self._client = client
        self._interval_s = interval_s
        self._sector_refresh_days = sector_refresh_days
        self._probe_budget = probe_budget
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self._sectors_refreshed_on: date | None = None
        self.ready = asyncio.Event()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="bist-fundamentals")
        logger.info("bist_fundamentals_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("bist_fundamentals_stopped")

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.refresh_sectors()
                await self.probe_groups()
                await self.refresh_recent()
                self.ready.set()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("bist_fundamentals_cycle_failed", error=str(exc))
            await asyncio.sleep(self._interval_s)

    async def refresh_sectors(self, *, force: bool = False) -> int:
        """Attach a KAP sector to every instrument, in one request."""
        today = get_clock().now().date()
        if not force and self._sectors_refreshed_on is not None:
            if (today - self._sectors_refreshed_on).days < self._sector_refresh_days:
                return 0
        assignments = await self._client.fetch_sectors()
        async with get_session() as session:
            written = await repository.set_sectors(session, assignments)
        self._sectors_refreshed_on = today
        logger.info("bist_sectors_stored", assignments=written)
        return written

    async def probe_groups(self, *, budget: int | None = None) -> dict[str, Any]:
        """Establish which statement group each unprobed company reports under.

        The timestamp is written whether or not a group was found. A company
        that answers nothing under all three candidates is not retried next
        cycle: three wasted requests a head, every cycle, forever, is what
        re-probing on a NULL group would cost.
        """
        limit = self._probe_budget if budget is None else budget
        async with get_session() as session:
            pending = await repository.unprobed_tickers(session)
        pending = pending[:limit]
        if not pending:
            return {"probed": 0, "resolved": 0, "pending": 0}

        # The probe year is the last COMPLETE fiscal year: the current one may
        # have no December filing yet, and an empty answer for that reason would
        # be recorded as "this company files nothing".
        yil = get_clock().now().year - 1
        resolved = 0
        for ticker in pending:
            try:
                grup = await self._client.resolve_group(ticker, yil=yil)
            except BistFault as exc:
                # A transport failure is not evidence about the group, so the
                # ticker stays unprobed and is picked up next cycle.
                logger.warning("bist_group_probe_failed", ticker=ticker, error=str(exc))
                continue
            now = get_clock().now()
            async with get_session() as session:
                await repository.set_financial_group(session, ticker=ticker, grup=grup, now=now)
            if grup is not None:
                resolved += 1
        logger.info("bist_groups_probed", probed=len(pending), resolved=resolved)
        return {"probed": len(pending), "resolved": resolved, "pending": max(0, len(pending) - limit)}

    async def refresh_recent(self, *, years_back: int = 1) -> dict[str, Any]:
        """Re-read the fiscal years that can still change.

        One request per company-year: the endpoint takes four (year, period)
        pairs, and a fiscal year has exactly four cumulative periods.
        """
        now = get_clock().now()
        current = now.year
        years = [current - offset for offset in range(years_back + 1)]

        async with get_session() as session:
            tickers = await repository.financial_tickers(session)
        if not tickers:
            return {"companies": 0, "lines": 0}

        lines_written = 0
        for ticker, grup in tickers:
            for yil in years:
                periods = [(yil, ay) for ay in PERIODS]
                try:
                    lines = await self._client.fetch_financials(ticker, grup=grup, periods=periods)
                except BistFault as exc:
                    logger.warning("bist_financials_fetch_failed", ticker=ticker, yil=yil, error=str(exc))
                    continue
                if not lines:
                    continue
                async with get_session() as session:
                    lines_written += await repository.upsert_financials(session, lines, now=now)
        logger.info("bist_financials_stored", companies=len(tickers), years=len(years), lines=lines_written)
        return {"companies": len(tickers), "lines": lines_written}
