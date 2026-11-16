"""Walking Borsa İstanbul into the database.

Unlike the fund lane, which gets 1058 rows from one call, BIST costs one call
per ticker — about 800 of them. So the cycle is built around not repeating work:

* **Identity is refreshed rarely.** KAP's company list changes on the scale of
  months, and it is one 1.5 MB page for the whole market.
* **History is asked for from where it stopped.** A ticker with data through
  Friday is asked for Friday onwards, not for five years. The first pass is the
  expensive one; every pass after it is a few days per ticker.
* **A ticker the source refuses is marked, not retried forever.** Roughly a
  quarter of KAP's codes are member identifiers that never trade.

The one rule worth stating twice: **closes come from the history endpoint, never
from the live quote.** ``dayClose`` is the last traded price during the session
and yesterday's close before the open, so writing it against today's date would
either record an intraday tick as official or copy yesterday's number forward.
The quote is used only to enrich the row whose date it actually belongs to.

That rule alone is not enough, because the history endpoint carries the session
in progress too: while the market trades, its last point is a live price
labelled with today's date. So the ingester keeps only sessions that have
settled — and reads every timestamp in Istanbul time, since the source stamps
daily points at local midnight and reading them as UTC labels the whole table
one day early.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

from market_data_svc.bist import projector, repository
from market_data_svc.bist.client import ISTANBUL, BistClient, BistFault, settled_hours, settled_sessions
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

#: How far back the first pass reaches. Five years matches the fund lane, so a
#: fund's category index and a share's series cover the same ground.
DEFAULT_BACKFILL_YEARS = 5

#: Re-asked on every pass even when the stored history looks current, because
#: the source revises recent sessions and a market holiday leaves a gap that
#: would otherwise never be filled.
_OVERLAP_DAYS = 7

#: How far back the hourly series is fetched on a first pass. The source serves
#: at least two years of it; an hourly chart is read for recent trading rather
#: than for 2021, and 629 shares times two years of session hours is already
#: about four times the daily table.
HOURLY_BACKFILL_DAYS = 730

#: Days of stored hourly series re-asked each pass. Small — the only thing that
#: changes is the hour that just closed — but non-zero, because a failed cycle
#: leaves a gap nothing else would fill.
_HOURLY_OVERLAP_DAYS = 3

#: How long a quote sample is kept. It is only ever read to fill the hour it
#: brackets, and that happens within the refresh overlap — so anything older is
#: a row with no reader. Generous next to the overlap so a few failed cycles
#: cannot drop a sample that is still needed.
_SAMPLE_RETENTION_DAYS = 10


class BistIngester:
    """Periodic BIST universe + price ingest."""

    def __init__(
        self,
        *,
        client: BistClient,
        interval_s: float = 3600.0,
        backfill_years: int = DEFAULT_BACKFILL_YEARS,
        company_refresh_days: int = 7,
    ) -> None:
        self._client = client
        self._interval_s = interval_s
        self._backfill_years = backfill_years
        self._company_refresh_days = company_refresh_days
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self._companies_refreshed_on: date | None = None
        self.ready = asyncio.Event()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="bist-ingester")
        logger.info("bist_ingester_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("bist_ingester_stopped")

    #: The cycle's steps, in order. Named so a failure can say which one.
    _STEPS = ("refresh_companies", "refresh_prices", "refresh_hourly")

    async def _loop(self) -> None:
        while self._running:
            # Each step is guarded on its own. They were once inside a single
            # try, and when the daily projection started raising on a share
            # count too large for an int column, the hourly refresh after it
            # never ran either — so one bad column stalled the whole venue's
            # data rather than one part of it. A step that fails should cost
            # only itself.
            for step in self._STEPS:
                try:
                    await getattr(self, step)()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 — one bad step must not end the loop
                    logger.warning("bist_step_failed", step=step, error=str(exc))
            self.ready.set()
            await asyncio.sleep(self._interval_s)

    async def refresh_companies(self, *, force: bool = False) -> int:
        """KAP's company list. Cheap in calls, expensive in bytes — so, rarely."""
        today = get_clock().now().date()
        if not force and self._companies_refreshed_on is not None:
            age = (today - self._companies_refreshed_on).days
            if age < self._company_refresh_days:
                return 0
        companies = await self._client.fetch_companies()
        now = get_clock().now()
        async with get_session() as session:
            written = await repository.upsert_companies(session, companies, today=today, now=now)
        self._companies_refreshed_on = today
        logger.info("bist_companies_stored", companies=written)
        return written

    async def refresh_prices(self) -> dict[str, Any]:
        """One pass over the universe: closes, then the session's enrichment."""
        today = get_clock().now().date()
        async with get_session() as session:
            # Untested tickers are included so a newly listed line gets its
            # first chance; after that the stored flag narrows the walk.
            tickers = await repository.traded_tickers(session, include_untested=True)
            stored_through = await repository.last_sessions(session)

        earliest = today - timedelta(days=365 * self._backfill_years)
        walked = written = traded = refused = failed = 0
        for ticker in tickers:
            walked += 1
            last = stored_through.get(ticker)
            first = max(earliest, last - timedelta(days=_OVERLAP_DAYS)) if last else earliest
            try:
                # Settled sessions only: while the market trades, the history
                # endpoint's last point is a live price wearing today's date.
                closes = settled_sessions(
                    await self._client.fetch_history(ticker, first=first, last=today),
                    now=get_clock().now(),
                )
            except BistFault as exc:
                failed += 1
                logger.warning("bist_history_failed", ticker=ticker, error=str(exc))
                continue

            now = get_clock().now()
            async with get_session() as session:
                if closes:
                    written += await repository.upsert_closes(session, ticker=ticker, closes=closes, now=now)
                # The source refusing a ticker by name is the universe filter.
                # Recorded either way, so a line that starts trading is picked
                # up on the next pass rather than staying invisible.
                await repository.mark_traded(session, ticker=ticker, traded=bool(closes), now=now)
            if closes:
                traded += 1
                await self._enrich_latest(ticker, closes[-1][0])
            else:
                refused += 1

        # Published as candles at the end of the pass, so the chart page and
        # everything else that reads market_data.candles sees BIST without a
        # reader of its own.
        async with get_session() as session:
            projected = await projector.project(session)

        result = {
            "projected": projected,
            "walked": walked,
            "traded": traded,
            "refused": refused,
            "failed": failed,
            "closes_written": written,
        }
        logger.info("bist_prices_stored", **result)
        return result

    async def refresh_hourly(self) -> dict[str, Any]:
        """Session-hour bars, straight into the candle table.

        Separate from the daily walk because it has no enrichment step and its
        own backfill horizon: two years of hours is roughly four times the
        daily table, and there is nothing to gain by re-asking for all of it
        every cycle.
        """
        today = get_clock().now().date()
        async with get_session() as session:
            tickers = await repository.traded_tickers(session)
            stored_through = await projector.last_hourly(session)

        earliest = today - timedelta(days=HOURLY_BACKFILL_DAYS)
        walked = written = failed = 0
        for ticker in tickers:
            walked += 1
            last = stored_through.get(ticker)
            first = (
                max(earliest, last.astimezone(ISTANBUL).date() - timedelta(days=_HOURLY_OVERLAP_DAYS))
                if last
                else earliest
            )
            try:
                bars = settled_hours(
                    await self._client.fetch_hourly(ticker, first=first, last=today),
                    now=get_clock().now(),
                )
            except BistFault as exc:
                failed += 1
                logger.warning("bist_hourly_failed", ticker=ticker, error=str(exc))
                continue
            if not bars:
                continue
            async with get_session() as session:
                written += await projector.store_hourly(session, ticker, bars)

        # Samples older than the hourly refresh window have already been
        # folded into the candles they describe and nothing reads them again.
        async with get_session() as session:
            pruned = await repository.prune_quote_samples(
                session, before=get_clock().now() - timedelta(days=_SAMPLE_RETENTION_DAYS)
            )

        result = {"walked": walked, "bars_written": written, "failed": failed, "samples_pruned": pruned}
        logger.info("bist_hourly_stored", **result)
        return result

    async def _enrich_latest(self, ticker: str, session_date: date) -> None:
        """Attach open/high/low/volume/market cap to the session they belong to.

        The quote's own ``updateDate`` decides. A snapshot taken today cannot
        describe Friday's session, so when the dates disagree only the columns
        that are genuinely point-in-time would be wrong — and rather than pick
        which, the whole enrichment is skipped.
        """
        try:
            quote = await self._client.fetch_quote(ticker)
        except BistFault as exc:
            logger.warning("bist_quote_failed", ticker=ticker, error=str(exc))
            return
        if quote is None:
            return
        now = get_clock().now()
        async with get_session() as session:
            # Sampled here rather than in its own pass: this call already
            # happened, and an hourly reading of the cumulative volume is all
            # the hourly bars need to carry a real one.
            await repository.insert_quote_sample(
                session,
                {
                    "ticker": ticker,
                    "alindi": quote.guncelleme or now,
                    "kumulatif_hacim": quote.hacim,
                    "gun_yuksek": quote.yuksek,
                    "gun_dusuk": quote.dusuk,
                    "son_fiyat": quote.kapanis,
                    "now": now,
                },
            )
            # Size first, and unconditionally: it is price times shares as of
            # the read, not a claim about a session. Skipping it on a date
            # mismatch left every row null during trading hours.
            await repository.update_size(
                session,
                {
                    "ticker": ticker,
                    "piyasa_degeri": quote.piyasa_degeri,
                    "fiili_dolasim": quote.fiili_dolasim,
                    "olculdu": quote.guncelleme or now,
                },
            )
        if quote.guncelleme is None or quote.guncelleme.date() != session_date:
            return
        async with get_session() as session:
            await repository.enrich_session(
                session,
                {
                    "ticker": ticker,
                    "tarih": session_date,
                    "acilis": quote.acilis,
                    "yuksek": quote.yuksek,
                    "dusuk": quote.dusuk,
                    "hacim": quote.hacim,
                    "islem_adedi": quote.islem_adedi,
                    "piyasa_degeri": quote.piyasa_degeri,
                    "fiili_dolasim": quote.fiili_dolasim,
                    "now": now,
                },
            )
