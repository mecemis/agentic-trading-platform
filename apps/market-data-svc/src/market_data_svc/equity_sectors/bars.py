"""Adjusted daily bars for the sector ETFs and the whole company universe.

Three things separate this from the squeeze lane's hydrator, and each is the
reason it exists rather than being reused:

**Adjusted, not raw — and under two bases.** On raw bars a distribution reads as
a crash: XLK's trailing year is -26.2% raw and +47.6% adjusted. But the two
analytics lanes want different corrections. The sector board compares
performance, so it wants total return (`all`); the squeeze scan measures the
excursion a position actually experiences, where a dividend gap is a real print
the stop sees and only a SPLIT is arithmetic to be undone (`split`). Both are
fetched and stored side by side, keyed by basis, so neither lane reads the
other's answer. The trading path still wants raw, which stays in `candles`.

**Batched, not per symbol.** The universe is thousands of names. Alpaca serves
many symbols per request and pages with a token, so a cycle is tens of requests
rather than thousands — the difference between minutes and hours.

**Idempotent by UPDATE, not by DO NOTHING.** Adjusted history is rewritten by
corporate actions: a split lands and every prior close for that symbol changes.
An insert that skipped existing rows would freeze precisely the rows that needed
correcting, so the upsert overwrites and a periodic full refresh re-reads them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from market_data_svc.adapters.alpaca import ALPACA_DATA_URL
from market_data_svc.equity_sectors import repository
from market_data_svc.equity_sectors.sectors import TRACKED_ETFS
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

#: Symbols per request. Alpaca accepts more, but a longer query string starts
#: tripping URL limits and one oversized batch failing costs the whole page.
BATCH_SIZE = 100
#: Alpaca's documented ceiling for a bars page.
PAGE_LIMIT = 10_000
#: The two corrections stored. `all` = split + dividend (total return, sector
#: comparisons); `split` = splits only (price path as experienced, squeeze
#: excursions). Order matters only for logging.
BASES: tuple[str, ...] = ("all", "split")


def _rfc3339(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def map_bars(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten Alpaca's ``{symbol: [bar, ...]}`` into insert rows.

    A daily bar's timestamp is its session date; anything unparseable is skipped
    rather than crashing the batch, because one malformed row must not cost the
    other ninety-nine symbols in the request.
    """
    out: list[dict[str, Any]] = []
    for symbol, bars in (payload.get("bars") or {}).items():
        for bar in bars or []:
            try:
                trade_date = datetime.fromisoformat(str(bar["t"]).replace("Z", "+00:00")).date()
                out.append(
                    {
                        "symbol": str(symbol).upper(),
                        "trade_date": trade_date,
                        "open": float(bar["o"]),
                        "high": float(bar["h"]),
                        "low": float(bar["l"]),
                        "close": float(bar["c"]),
                        "volume": int(bar.get("v") or 0),
                    }
                )
            except (KeyError, TypeError, ValueError):
                continue
    return out


class EquityAdjustedBarHydrator:
    """Keeps ``equity_daily_adjusted`` current for the ETFs plus the universe."""

    def __init__(
        self,
        *,
        api_key_id: str,
        api_secret_key: str,
        universe_source: Callable[[], Awaitable[list[str]]],
        base_url: str = ALPACA_DATA_URL,
        feed: str = "sip",
        history_days: int = 500,
        interval_s: float = 21_600.0,
        request_timeout_s: float = 60.0,
        sip_delay_minutes: float = 16.0,
        full_refresh_interval_days: float = 7.0,
        max_pages_per_batch: int = 40,
        job: str = "equity_adjusted_bars",
    ) -> None:
        self._api_key_id = api_key_id
        self._api_secret_key = api_secret_key
        self._universe_source = universe_source
        self._base_url = base_url
        self._feed = feed
        #: Two years of sessions: enough for a 12-month relative-strength read
        #: with a full year of prior context behind it.
        self._history_days = history_days
        self._interval_s = interval_s
        self._request_timeout_s = request_timeout_s
        #: The free SIP plan refuses a window reaching into the last 15 minutes
        #: with 403 for the WHOLE request, so every window ends at the delayed
        #: edge. Learned the expensive way on the squeeze lane.
        self._sip_delay_minutes = sip_delay_minutes
        #: Corporate actions rewrite history, so the whole series is periodically
        #: re-read rather than only extended. The boundary is PERSISTED: it used
        #: to reset on start, which was fine when restarts were rare and became
        #: expensive once every merge deployed the stack — four deploys in a day
        #: meant four full rewrites of 3,737 symbols and 4.36M rows, eleven
        #: minutes each, every one of them delaying the view rebuild behind it.
        self._full_refresh_interval = timedelta(days=full_refresh_interval_days)
        self._max_pages_per_batch = max_pages_per_batch
        self._job = job
        #: Cache of the stored boundary. Loaded on the first cycle; None here
        #: means "not read yet", which is why the load is explicit rather than
        #: inferred from the value.
        self._last_full_refresh: datetime | None = None
        self._boundary_loaded = False
        self._task: asyncio.Task[None] | None = None
        self._running = False
        #: Set after the first cycle, successfully or not — the sector worker
        #: waits on it rather than scoring against an empty table.
        self.first_cycle_complete = asyncio.Event()

    async def start(self) -> None:
        if self._running:
            logger.warning("equity_adjusted_hydrator_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="equity-adjusted-bars")
        logger.info("equity_adjusted_hydrator_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("equity_adjusted_hydrator_stopped")

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("equity_adjusted_hydrate_failed", error=str(exc))
            finally:
                self.first_cycle_complete.set()
            await asyncio.sleep(self._interval_s)

    async def _load_boundary(self) -> None:
        """Read the stored refresh boundary once per process.

        A failed read is treated as "never refreshed": doing the expensive,
        correct thing on a database wobble beats skipping a rewrite the series
        may genuinely need.
        """
        if self._boundary_loaded:
            return
        try:
            async with get_session() as session:
                self._last_full_refresh = await repository.last_full_refresh_at(session, job=self._job)
        except Exception:
            logger.exception("equity_adjusted_refresh_boundary_read_failed")
            self._last_full_refresh = None
        self._boundary_loaded = True

    def _needs_full_refresh(self, now: datetime) -> bool:
        return self._last_full_refresh is None or (now - self._last_full_refresh) >= self._full_refresh_interval

    async def run_once(self) -> dict[str, int]:
        symbols = list(dict.fromkeys([*TRACKED_ETFS, *(await self._universe_source())]))
        if not symbols:
            logger.info("equity_adjusted_hydrate_skipped", reason="empty_universe")
            return {"symbols": 0, "rows": 0}

        now = get_clock().now()
        edge = now - timedelta(minutes=self._sip_delay_minutes)
        await self._load_boundary()
        full = self._needs_full_refresh(now)

        async with get_session() as session:
            cursors = {} if full else await repository.latest_bar_dates(session)

        written = 0
        async with httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._request_timeout_s,
            headers={
                "APCA-API-KEY-ID": self._api_key_id,
                "APCA-API-SECRET-KEY": self._api_secret_key,
            },
        ) as client:
            for start in range(0, len(symbols), BATCH_SIZE):
                batch = symbols[start : start + BATCH_SIZE]
                written += await self._hydrate_batch(client, batch, cursors=cursors, edge=edge, now=now)

        if full:
            self._last_full_refresh = now
            try:
                async with get_session() as session:
                    await repository.record_full_refresh(session, job=self._job, at=now)
                    await session.commit()
            except Exception:
                # The rewrite itself already landed; failing to record it only
                # costs one extra rewrite next cycle.
                logger.exception("equity_adjusted_refresh_boundary_write_failed")
        logger.info(
            "equity_adjusted_hydrate_cycle",
            symbols=len(symbols),
            rows=written,
            full_refresh=full,
        )
        return {"symbols": len(symbols), "rows": written}

    async def _hydrate_batch(
        self,
        client: httpx.AsyncClient,
        batch: list[str],
        *,
        cursors: dict[str, date],
        edge: datetime,
        now: datetime,
    ) -> int:
        # One window for the batch, taken from its OLDEST cursor: fetching a few
        # redundant sessions for the rest is free (the upsert absorbs them) and
        # far cheaper than a request per symbol.
        known = [cursors[s] for s in batch if s in cursors]
        if known and len(known) == len(batch):
            start_date = min(known) + timedelta(days=1)
            window_start = datetime.combine(start_date, datetime.min.time(), tzinfo=UTC)
        else:
            window_start = edge - timedelta(days=self._history_days)
        if window_start >= edge:
            return 0

        written = 0
        for basis in BASES:
            params: dict[str, Any] = {
                "symbols": ",".join(batch),
                "timeframe": "1Day",
                "start": _rfc3339(window_start),
                "end": _rfc3339(edge),
                "feed": self._feed,
                "adjustment": basis,
                "limit": PAGE_LIMIT,
                "sort": "asc",
            }
            for _ in range(self._max_pages_per_batch):
                try:
                    response = await client.get("/v2/stocks/bars", params=params)
                    response.raise_for_status()
                except httpx.HTTPError as exc:
                    logger.warning(
                        "equity_adjusted_batch_failed",
                        symbols=len(batch),
                        adjustment=basis,
                        error=str(exc),
                    )
                    # Move on to the other basis rather than abandoning both:
                    # half a series is more useful than none, and the next cycle
                    # retries what failed.
                    break
                payload = response.json()
                rows = map_bars(payload)
                if rows:
                    async with get_session() as session:
                        written += await repository.upsert_bars(session, rows, adjustment=basis, now=now)
                token = payload.get("next_page_token")
                if not token:
                    break
                params["page_token"] = token
        return written
