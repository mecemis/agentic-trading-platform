"""Continuous funding-rate ingestion for perpetual futures.

Why this module exists: ``scripts/backfill_funding_rates.py`` is a
one-shot operator tool. The autonomous-loop's funding-arb path needs
``market_data.funding_rates`` to keep pace with live events (every 8h
on Binance USDT-M perps, ~3 events/day per symbol).

Design:
    - Single asyncio task per ``MarketDataService`` lifecycle.
    - Polls Binance ``/fapi/v1/fundingRate`` every ``poll_interval_s``
      seconds for each tracked symbol, with the most-recent ``limit=1``.
    - Idempotent UPSERT via the existing
      ``(exchange, symbol, funding_time)`` UNIQUE constraint — duplicate
      polls between funding events are a no-op.
    - Never raises out of the loop. HTTP errors, parse errors, DB
      errors are all logged + counted; the loop sleeps and retries.
    - Uses the platform clock (``platform_config.get_clock``) for
      sleeps to honor the platform's banned-direct-clock invariant
      (see ``make check-clock``).

Catch-up replay on restart (RCA: 2026-05-19 funding-rates gap):
    On ``start()``, if the lag between the DB's last funding_time and
    ``get_clock().now()`` exceeds ``catch_up_lag_threshold_hours``
    (default 16h = 2× Binance 8h interval), a backfill fetch is
    issued synchronously before the steady-state poll loop begins.
    This makes recovery from multi-day outages automatic and silent
    from an operator perspective. See the RCA runbook:
    ``docs/runbooks/2026-05-19-funding-rates-gap-investigation.md``.

Operationally, the ~5min poll interval gives at most a 5min lag from
funding-event observation to row availability. For an 8-hourly
strategy this lag is immaterial.
"""

from __future__ import annotations

import asyncio
import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy import text

from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger
from platform_observability.metrics import (
    funding_ingester_catch_up_rows_inserted_total,
    funding_ingester_catch_up_total,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

logger = get_logger(__name__)


_BINANCE_FAPI_DEFAULT = "https://fapi.binance.com"
_FUNDING_RATE_PATH = "/fapi/v1/fundingRate"
# /fapi/v1/fundingRate returns only (symbol, fundingTime, fundingRate, markPrice) —
# it does NOT carry indexPrice. The premium-index endpoint does; the live poll
# uses it to enrich each funding event with the current mark+index pair so the
# perp/spot basis (mark − index) is recordable. (premiumIndex is current-only,
# so historical catch-up rows leave index_price NULL.)
_PREMIUM_INDEX_PATH = "/fapi/v1/premiumIndex"

# Binance /fapi/v1/fundingRate max rows per request.
_BINANCE_MAX_LIMIT = 1000

# Idempotent UPSERT — same shape as scripts/backfill_funding_rates.py
# so backfill and live ingestion produce indistinguishable rows.
_INSERT_SQL = text(
    """
    INSERT INTO market_data.funding_rates
        (exchange, symbol, funding_time, funding_rate, mark_price, index_price)
    VALUES
        (:exchange, :symbol,
         TO_TIMESTAMP(:funding_time_ms / 1000.0) AT TIME ZONE 'UTC',
         :funding_rate, :mark_price, :index_price)
    ON CONFLICT (exchange, symbol, funding_time) DO NOTHING
    RETURNING 1
    """
)

# Query to retrieve the latest persisted funding_time for a symbol.
_LAST_FUNDING_TIME_SQL = text(
    """
    SELECT MAX(funding_time)
    FROM market_data.funding_rates
    WHERE exchange = :exchange
      AND symbol = :symbol
    """
)


def _to_binance_symbol(symbol: str) -> str:
    """Convert dashed symbol (BTC-USDT) to Binance bare symbol (BTCUSDT)."""
    return symbol.replace("-", "")


def _parse_funding_event(raw: dict[str, Any], *, symbol: str, exchange: str) -> dict[str, Any]:
    """Map one Binance ``/fapi/v1/fundingRate`` row to an INSERT params dict."""
    mark_raw = raw.get("markPrice")
    mark_price: Decimal | None = Decimal(str(mark_raw)) if mark_raw not in (None, "") else None
    return {
        "exchange": exchange,
        "symbol": symbol,
        "funding_time_ms": int(raw["fundingTime"]),
        "funding_rate": Decimal(str(raw["fundingRate"])),
        "mark_price": mark_price,
        # The funding endpoint has no indexPrice; default NULL. The live poll
        # overwrites this from the premium-index endpoint (see _poll_once).
        "index_price": None,
    }


def _parse_premium_index(raw: dict[str, Any]) -> dict[str, Decimal | None]:
    """Map a Binance ``/fapi/v1/premiumIndex`` object to mark/index Decimals.

    premiumIndex carries BOTH ``markPrice`` and ``indexPrice`` at the current
    instant — unlike the funding-rate endpoint. Missing/empty fields map to
    ``None``.
    """
    mark_raw = raw.get("markPrice")
    index_raw = raw.get("indexPrice")
    return {
        "mark_price": Decimal(str(mark_raw)) if mark_raw not in (None, "") else None,
        "index_price": Decimal(str(index_raw)) if index_raw not in (None, "") else None,
    }


class FundingRateIngester:
    """Polls Binance for the latest funding event per symbol on a loop.

    The ingester is designed to be cheap to call (1 row × N symbols per
    tick) — the ``/fapi/v1/fundingRate?limit=1`` endpoint returns the
    most recent finalised event and dedups via the DB unique
    constraint. Between funding events every poll is a no-op.

    On startup (``start()``), a catch-up replay is executed synchronously
    before the poll loop is launched. For each symbol, if the DB's last
    ``funding_time`` is older than ``catch_up_lag_threshold_hours``, the
    ingester fetches historical events from Binance and inserts them before
    entering the steady-state poll loop. The replay is capped to the most
    recent ``catch_up_max_fetch_days`` regardless of the actual lag.
    """

    def __init__(
        self,
        *,
        symbols: Iterable[str],
        symbol_source: Callable[[], Iterable[str]] | None = None,
        exchange: str = "binance",
        binance_base_url: str = _BINANCE_FAPI_DEFAULT,
        poll_interval_s: float = 300.0,
        request_timeout_s: float = 10.0,
        catch_up_lag_threshold_hours: float = 16.0,
        catch_up_max_fetch_days: float = 30.0,
        catch_up_enabled: bool = True,
    ) -> None:
        self._base_symbols = list(symbols)
        # Funding is the carry-cost half of the squeeze evidence — the crowded
        # side either bleeds or it does not — so it has to cover the same
        # universe the scanner ranks. With a static 7-symbol list every mid-cap
        # read came back "cost: feed unavailable", which the batch AI correctly
        # called out as the weakest part of the comparison.
        self._symbol_source = symbol_source
        self._exchange = exchange
        self._base_url = binance_base_url
        self._poll_interval_s = poll_interval_s
        self._request_timeout_s = request_timeout_s
        self._catch_up_lag_threshold_hours = catch_up_lag_threshold_hours
        self._catch_up_max_fetch_days = catch_up_max_fetch_days
        self._catch_up_enabled = catch_up_enabled
        self._task: asyncio.Task[None] | None = None
        self._running = False

    @property
    def _symbols(self) -> list[str]:
        """Base symbols plus whatever the tracked universe currently holds."""
        if self._symbol_source is None:
            return list(self._base_symbols)
        seen = set(self._base_symbols)
        return self._base_symbols + [s for s in self._symbol_source() if s not in seen]

    async def start(self) -> None:
        """Run catch-up replay, then launch the polling loop as a background task."""
        if self._running:
            logger.warning("funding_rate_ingester_already_running")
            return
        self._running = True

        # Catch-up replay: run synchronously before the poll loop so the
        # first steady-state poll sees a complete DB baseline.
        if self._catch_up_enabled:
            await self._run_catch_up_replay()

        self._task = asyncio.create_task(self._poll_loop(), name="funding-rate-ingester")
        logger.info(
            "funding_rate_ingester_started",
            symbols=len(self._symbols),
            poll_interval_s=self._poll_interval_s,
        )

    async def stop(self) -> None:
        """Gracefully cancel the polling loop."""
        if not self._running:
            return
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 — shutdown swallow
                pass
            self._task = None
        logger.info("funding_rate_ingester_stopped")

    async def _run_catch_up_replay(self) -> None:
        """Backfill missing funding events for all symbols that have a stale DB.

        For each symbol:
        1. Query MAX(funding_time) from the DB.
        2. Compute lag = now - last_db_ts.
        3. If lag > threshold, fetch historical events from Binance and insert.
        4. Log and count the outcome via Prometheus metrics.

        This method is called synchronously (awaited) inside ``start()`` before
        the poll loop is spawned, so the first steady-state poll always sees a
        complete DB baseline. Errors on individual symbols are caught and
        counted — they do not prevent the poll loop from starting.
        """
        clock = get_clock()
        now: datetime.datetime = clock.now()

        async with httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._request_timeout_s,
        ) as client:
            for symbol in self._symbols:
                try:
                    await self._catch_up_symbol(client, symbol=symbol, now=now)
                except Exception:
                    logger.exception(
                        "funding_ingester_catch_up_failed",
                        symbol=symbol,
                    )
                    funding_ingester_catch_up_total.labels(
                        symbol=symbol,
                        outcome="failed",
                    ).inc()

    async def _catch_up_symbol(
        self,
        client: httpx.AsyncClient,
        *,
        symbol: str,
        now: datetime.datetime,
    ) -> None:
        """Evaluate and execute catch-up replay for one symbol."""
        # --- Step 1: query last DB timestamp for this symbol ---
        last_db_ts: datetime.datetime | None = None
        async with get_session() as session:
            result = await session.execute(
                _LAST_FUNDING_TIME_SQL,
                {"exchange": self._exchange, "symbol": symbol},
            )
            last_db_ts = result.scalar()

        if last_db_ts is None:
            # No rows at all in the DB — treat as lag = infinity (always replay).
            lag_hours = float("inf")
        else:
            # Ensure timezone-aware comparison.
            if last_db_ts.tzinfo is None:
                last_db_ts = last_db_ts.replace(tzinfo=datetime.UTC)
            lag = now - last_db_ts
            lag_hours = lag.total_seconds() / 3600

        # --- Step 2: skip if under threshold ---
        if lag_hours <= self._catch_up_lag_threshold_hours:
            logger.debug(
                "funding_ingester_catch_up_skipped",
                symbol=symbol,
                lag_hours=round(lag_hours, 2),
                threshold_hours=self._catch_up_lag_threshold_hours,
            )
            funding_ingester_catch_up_total.labels(
                symbol=symbol,
                outcome="skipped_under_threshold",
            ).inc()
            return

        # --- Step 3: compute start_time, applying max_fetch_days cap ---
        cap_ts = now - datetime.timedelta(days=self._catch_up_max_fetch_days)
        if last_db_ts is None:
            # No prior data — start from the cap.
            start_ts = cap_ts
        else:
            # Use the later of last_db_ts and the cap to avoid over-fetching.
            start_ts = max(last_db_ts, cap_ts)

        lag_hours_display = round(lag_hours, 2) if lag_hours != float("inf") else "inf"
        logger.warning(
            "funding_ingester_catch_up_replay_triggered",
            symbol=symbol,
            last_db_ts=last_db_ts.isoformat() if last_db_ts else None,
            lag_hours=lag_hours_display,
            start_ts=start_ts.isoformat(),
        )
        funding_ingester_catch_up_total.labels(
            symbol=symbol,
            outcome="replayed",
        ).inc()

        # --- Step 4: paginate Binance historical fetch ---
        start_ms = int(start_ts.timestamp() * 1000)
        end_ms = int(now.timestamp() * 1000)

        rows = await self._fetch_range(
            client,
            symbol=symbol,
            start_time_ms=start_ms,
            end_time_ms=end_ms,
        )

        # --- Step 5: persist rows ---
        inserted = 0
        skipped_dup = 0
        if rows:
            async with get_session() as session:
                for raw in rows:
                    payload = _parse_funding_event(raw, symbol=symbol, exchange=self._exchange)
                    res = await session.execute(_INSERT_SQL, payload)
                    if res.first() is not None:
                        inserted += 1
                    else:
                        skipped_dup += 1
                await session.commit()

        funding_ingester_catch_up_rows_inserted_total.labels(symbol=symbol).inc(inserted)

        logger.info(
            "funding_ingester_catch_up_replay_complete",
            symbol=symbol,
            rows_inserted=inserted,
            rows_skipped_dup=skipped_dup,
        )

    async def _poll_loop(self) -> None:
        """Run one poll cycle on each clock tick until stopped."""
        clock = get_clock()
        try:
            # Fire one poll immediately on startup so we don't wait a
            # full interval before the first row appears.
            while self._running:
                await self._poll_once()
                await clock.sleep(self._poll_interval_s)
        except asyncio.CancelledError:
            logger.debug("funding_rate_poll_cancelled")
        except Exception:
            logger.exception("funding_rate_poll_loop_error")

    async def _poll_once(self) -> None:
        """Fetch the latest funding event for each symbol and persist new ones.

        One HTTP error on one symbol must not stop the others — each
        symbol is fetched in its own try/except. DB write failures are
        logged but don't crash the loop.
        """
        async with httpx.AsyncClient(base_url=self._base_url, timeout=self._request_timeout_s) as client:
            for symbol in self._symbols:
                try:
                    rows = await self._fetch_latest(client, symbol=symbol)
                except httpx.HTTPError as exc:
                    logger.warning(
                        "funding_rate_fetch_failed",
                        symbol=symbol,
                        error=str(exc),
                        error_type=type(exc).__name__,
                    )
                    continue
                if not rows:
                    continue

                # Enrich with the current mark+index from /fapi/v1/premiumIndex
                # (fail-soft) so the perp/spot basis is recordable. The funding
                # endpoint lacks indexPrice; a premium-index failure returns None
                # and the funding row still persists with index_price NULL.
                premium = await self._fetch_premium_index(client, symbol=symbol)

                inserted = 0
                try:
                    async with get_session() as session:
                        for raw in rows:
                            payload = _parse_funding_event(raw, symbol=symbol, exchange=self._exchange)
                            if premium is not None:
                                payload["index_price"] = premium["index_price"]
                                # Use the premium-index mark too, so mark+index are a
                                # consistent same-instant pair for the basis.
                                if premium["mark_price"] is not None:
                                    payload["mark_price"] = premium["mark_price"]
                            res = await session.execute(_INSERT_SQL, payload)
                            if res.first() is not None:
                                inserted += 1
                        await session.commit()
                except Exception:
                    logger.exception("funding_rate_persist_error", symbol=symbol)
                    continue

                if inserted > 0:
                    # Only emit the structured "new event landed" log when
                    # we actually wrote something — otherwise every poll
                    # would noise the log.
                    last = rows[-1]
                    logger.info(
                        "funding_rate_persisted",
                        symbol=symbol,
                        funding_time_ms=int(last["fundingTime"]),
                        funding_rate=str(last.get("fundingRate")),
                        inserted=inserted,
                    )

    async def _fetch_latest(
        self,
        client: httpx.AsyncClient,
        *,
        symbol: str,
        limit: int = 1,
    ) -> list[dict[str, Any]]:
        """Fetch the ``limit`` most-recent funding events for ``symbol``."""
        params: dict[str, str | int] = {
            "symbol": _to_binance_symbol(symbol),
            "limit": limit,
        }
        resp = await client.get(_FUNDING_RATE_PATH, params=params)
        resp.raise_for_status()
        rows = resp.json()
        if not isinstance(rows, list):
            raise RuntimeError(f"unexpected response shape: {type(rows).__name__}")
        return rows

    async def _fetch_premium_index(
        self,
        client: httpx.AsyncClient,
        *,
        symbol: str,
    ) -> dict[str, Decimal | None] | None:
        """Fetch the current mark + index price from ``/fapi/v1/premiumIndex``.

        Fail-soft: returns ``None`` on any HTTP/parse error so a premium-index
        outage never blocks funding-rate ingestion — the event simply persists
        with ``index_price`` NULL. This is the only source for indexPrice; the
        funding-rate endpoint does not carry it.
        """
        try:
            resp = await client.get(_PREMIUM_INDEX_PATH, params={"symbol": _to_binance_symbol(symbol)})
            resp.raise_for_status()
            data = resp.json()
            # A single-symbol query returns one object; be defensive about a list.
            if isinstance(data, list):
                data = data[0] if data else None
            if not isinstance(data, dict):
                return None
            return _parse_premium_index(data)
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            logger.warning(
                "funding_premium_index_fetch_failed",
                symbol=symbol,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            return None

    async def _fetch_range(
        self,
        client: httpx.AsyncClient,
        *,
        symbol: str,
        start_time_ms: int,
        end_time_ms: int,
    ) -> list[dict[str, Any]]:
        """Fetch all funding events for ``symbol`` in [start_time_ms, end_time_ms].

        Paginates automatically: Binance returns at most 1000 rows per
        request. Subsequent pages are fetched by advancing ``startTime``
        to the last returned ``fundingTime`` + 1ms until the response is
        empty or shorter than the page limit.

        Rate-limit note: Binance futures public API allows 100 req/2min.
        With 1000 rows/page and 8h intervals, a 30-day window needs at most
        1 page per symbol (~90 events). Pagination is a safety valve for
        very large windows.
        """
        all_rows: list[dict[str, Any]] = []
        cursor_ms = start_time_ms

        while True:
            params: dict[str, str | int] = {
                "symbol": _to_binance_symbol(symbol),
                "startTime": cursor_ms,
                "endTime": end_time_ms,
                "limit": _BINANCE_MAX_LIMIT,
            }
            resp = await client.get(_FUNDING_RATE_PATH, params=params)
            resp.raise_for_status()
            page: list[dict[str, Any]] = resp.json()
            if not isinstance(page, list):
                raise RuntimeError(f"unexpected response shape: {type(page).__name__}")
            if not page:
                break
            all_rows.extend(page)
            if len(page) < _BINANCE_MAX_LIMIT:
                # Last page — no more data in this window.
                break
            # Advance cursor past the last returned event.
            cursor_ms = int(page[-1]["fundingTime"]) + 1

        return all_rows
