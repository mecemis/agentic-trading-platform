"""Daily bars for the derived equity-squeeze universe.

The live equity ingestion covers 29 configured mega-caps. The squeeze universe
is a different, larger and *changing* set derived from short interest, so it
needs its own price history — without it the scan has short interest and nothing
to measure a move against.

Deliberately daily-only and deliberately separate from the live poller:

* **Daily.** The evidence is semi-monthly short interest and daily short volume;
  an hourly bar would add request volume without adding evidence, and the tape
  is measured against the same grid the rest of the equity read uses.
* **Separate.** The live poller's universe is configuration the operator owns.
  Rewriting it from a derived list would mean a FINRA file silently changing
  what the platform ingests for everything else, including the equity dashboard.

Bars are written through the same insert the operator backfill uses, so a bar
hydrated here is byte-identical to a live-ingested one.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, timedelta

import httpx

from market_data_svc.adapters.alpaca import ALPACA_DATA_URL, _load_latest_open_times_from_db
from market_data_svc.backfill.alpaca_fetch import fetch_chunk_alpaca, store_chunk_alpaca
from market_data_svc.equity_short.universe import wait_for_universe
from platform_config import get_clock
from platform_config.database import get_session
from platform_models import get_calendar
from platform_observability import get_logger

logger = get_logger(__name__)

EXCHANGE = "alpaca"
INTERVAL = "1d"


class EquityBarHydrator:
    """Fetches and stores daily bars for whatever the universe currently holds."""

    def __init__(
        self,
        *,
        api_key_id: str,
        api_secret_key: str,
        universe_source: Callable[[], Awaitable[list[str]]],
        base_url: str = ALPACA_DATA_URL,
        feed: str = "sip",
        adjustment: str = "raw",
        history_days: int = 900,
        interval_s: float = 3_600.0,
        max_concurrency: int = 4,
        request_timeout_s: float = 30.0,
        sip_delay_minutes: float = 16.0,
    ) -> None:
        self._api_key_id = api_key_id
        self._api_secret_key = api_secret_key
        self._universe_source = universe_source
        self._base_url = base_url
        self._feed = feed
        self._adjustment = adjustment
        # ~3.5 years of sessions: enough for this symbol's own conditional move
        # size to be measured rather than borrowed from the crypto constants.
        self._history_days = history_days
        self._interval_s = interval_s
        # Alpaca's free plan serves SIP history EXCEPT the most recent 15
        # minutes, and refuses the whole request with 403 — not a truncated
        # response — when the window's end reaches into that period. Every
        # request therefore ends at the delayed edge, exactly as the live
        # equity poller does.
        self._sip_delay_minutes = sip_delay_minutes
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self._request_timeout_s = request_timeout_s
        self._task: asyncio.Task[None] | None = None
        self._running = False
        #: Set once the first cycle has finished, successfully or not. The
        #: scorer waits on it: bars are ITS input, and a sweep that runs before
        #: any exist skips every symbol for "insufficient history" and then does
        #: nothing for a full interval.
        self.first_cycle_complete = asyncio.Event()

    async def start(self) -> None:
        if self._running:
            logger.warning("equity_bar_hydrator_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="equity-bar-hydrator")
        logger.info("equity_bar_hydrator_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("equity_bar_hydrator_stopped")

    async def _loop(self) -> None:
        await wait_for_universe(self._universe_source, worker="equity_bar_hydrator")
        while self._running:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("equity_bar_hydrate_cycle_failed", error=str(exc))
            finally:
                # Released even on failure: a waiter must not be held forever by
                # a feed that is down, it must proceed and report what it found.
                self.first_cycle_complete.set()
            await asyncio.sleep(self._interval_s)

    async def run_once(self) -> dict[str, int]:
        symbols = await self._universe_source()
        if not symbols:
            logger.info("equity_bar_hydrate_skipped", reason="empty_universe")
            return {"symbols": 0, "inserted": 0}

        now = get_clock().now()
        edge = now - timedelta(minutes=self._sip_delay_minutes)
        cursors = await _load_latest_open_times_from_db(EXCHANGE, INTERVAL)
        calendar = get_calendar(EXCHANGE)
        # The delayed edge is also what "the bar is still forming" is measured
        # against, so a bar this request could not have seen is not stored.
        edge_ms = int(edge.timestamp() * 1000)
        default_start = edge - timedelta(days=self._history_days)

        inserted = 0
        async with httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._request_timeout_s,
            headers={
                "APCA-API-KEY-ID": self._api_key_id,
                "APCA-API-SECRET-KEY": self._api_secret_key,
            },
        ) as client:

            async def _one(symbol: str) -> int:
                async with self._semaphore:
                    cursor = cursors.get(symbol)
                    # +1 day past the newest stored bar: re-requesting it would
                    # be harmless (the insert is idempotent) but pointless.
                    start = (cursor + timedelta(days=1)) if cursor is not None else default_start
                    if start.tzinfo is None:
                        start = start.replace(tzinfo=UTC)
                    if start >= edge:
                        return 0
                    try:
                        bars = await fetch_chunk_alpaca(
                            client,
                            symbol=symbol,
                            interval=INTERVAL,
                            start_ms=int(start.timestamp() * 1000),
                            end_ms=edge_ms,
                            feed=self._feed,
                            adjustment=self._adjustment,
                        )
                    except httpx.HTTPError as exc:
                        logger.warning("equity_bar_fetch_failed", symbol=symbol, error=str(exc))
                        return 0
                    if not bars:
                        return 0
                    async with get_session() as session:
                        outcome = await store_chunk_alpaca(
                            session,
                            bars,
                            symbol=symbol,
                            interval=INTERVAL,
                            exchange=EXCHANGE,
                            now_ms=edge_ms,
                            calendar=calendar,
                        )
                    return outcome.inserted

            results = await asyncio.gather(*(_one(s) for s in symbols))
            inserted = sum(results)

        logger.info("equity_bar_hydrate_cycle", symbols=len(symbols), inserted=inserted)
        return {"symbols": len(symbols), "inserted": inserted}
