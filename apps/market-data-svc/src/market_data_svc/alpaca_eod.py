"""End-of-day finalization for Alpaca US-equity daily bars (E1.3).

The live poller (``adapters/alpaca.py``) already emits the daily bar in
its post-close grace tail, but that snapshot is whatever the SIP feed
showed ~16-20 minutes after the close — late prints and corrections can
still revise it. This job re-fetches the **official** daily bar shortly
after every session close (calendar-aware, early closes included),
UPSERTs it into the candle store, and re-emits ``market.candle.closed``
only for bars that were missing or actually changed.

Idempotency contract (pinned by tests):

* store missing the bar → INSERT + publish (also heals a poller that
  was down for the day);
* store matches the official bar (numeric comparison at the DB's 8-dp
  scale) → **no write, no event** — running the job twice is a no-op;
* store differs → UPDATE + publish (features/regime recompute on the
  corrected bar);
* insert races the poller's grace-tail write → ``uq_candle`` wins, the
  conflict is logged and swallowed (the poller just published that bar).

Scheduling: a small loop wakes every ``check_interval_s``, computes the
most recent session whose ``close_at + finalize_delay`` has passed, and
finalizes it once per process lifetime (bounded memo). On startup this
naturally catch-up-finalizes the last completed session — cheap because
of the idempotency contract. Weekends/holidays do nothing.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from market_data_svc.adapters.alpaca import (
    ALPACA_DATA_URL,
    _from_alpaca_bar,
    _is_nats_safe_symbol,
    _rfc3339,
)
from market_data_svc.models import Candle
from platform_config import get_clock
from platform_config.database import get_session
from platform_config.nats_client import NatsBus
from platform_events.envelope import EventEnvelope
from platform_events.payloads.market import CandleClosedPayload
from platform_events.subjects import Subjects
from platform_models import TradingSession, get_calendar
from platform_observability import get_logger

logger = get_logger(__name__)

#: The candle store rounds Numeric(20, 8) to 8 decimal places; comparisons
#: quantize both sides to that scale so a rounding-only difference (e.g. a
#: recomputed quote_volume) never triggers a spurious update + re-emit.
_DB_SCALE = Decimal("1E-8")

#: How many finalized trading dates to remember before pruning the memo.
_FINALIZED_MEMO_KEEP = 10

#: Sessions to walk back when looking for the most recent finalizable
#: close (long weekend + holiday cluster is ≤ 4-5 calendar days).
_MAX_LOOKBACK_DAYS = 10

#: Safety cap on pagination — ~30 single-bar series can't realistically
#: paginate, but never loop unbounded on a surprising response.
_MAX_PAGES = 5

_NY_TZ = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class StoredDailyCandle:
    """The stored daily-bar fields that official finalization can revise."""

    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    quote_volume: Decimal
    trade_count: int
    close_time: datetime


class DailyCandleStore(Protocol):
    """Candle-store operations the finalizer needs (seam for unit tests)."""

    async def fetch(self, *, open_time: datetime) -> dict[str, StoredDailyCandle]:
        """Stored daily bars keyed by symbol for one shared open_time."""
        ...

    async def insert(self, payload: CandleClosedPayload, *, created_at: datetime) -> None:
        """Insert a new daily bar (raises ``IntegrityError`` on uq_candle)."""
        ...

    async def update(self, payload: CandleClosedPayload) -> None:
        """Overwrite the stored daily bar identified by the payload's key."""
        ...


class DbDailyCandleStore:
    """PostgreSQL implementation of ``DailyCandleStore``."""

    def __init__(self, *, exchange: str, interval: str = "1d") -> None:
        self._exchange = exchange
        self._interval = interval

    async def fetch(self, *, open_time: datetime) -> dict[str, StoredDailyCandle]:
        async with get_session() as session:
            stmt = select(Candle).where(
                Candle.exchange == self._exchange,
                Candle.interval == self._interval,
                Candle.open_time == open_time,
            )
            rows = (await session.execute(stmt)).scalars().all()
            return {
                row.symbol: StoredDailyCandle(
                    open=Decimal(str(row.open)),
                    high=Decimal(str(row.high)),
                    low=Decimal(str(row.low)),
                    close=Decimal(str(row.close)),
                    volume=Decimal(str(row.volume)),
                    quote_volume=Decimal(str(row.quote_volume)),
                    trade_count=int(row.trade_count),
                    close_time=row.close_time,
                )
                for row in rows
            }

    async def insert(self, payload: CandleClosedPayload, *, created_at: datetime) -> None:
        async with get_session() as session:
            session.add(
                Candle(
                    exchange=payload.exchange,
                    symbol=payload.symbol,
                    interval=payload.interval,
                    open_time=payload.open_time,
                    close_time=payload.close_time,
                    open=payload.open,
                    high=payload.high,
                    low=payload.low,
                    close=payload.close,
                    volume=payload.volume,
                    quote_volume=payload.quote_volume,
                    trade_count=payload.trade_count,
                    created_at=created_at,
                )
            )

    async def update(self, payload: CandleClosedPayload) -> None:
        async with get_session() as session:
            stmt = (
                update(Candle)
                .where(
                    Candle.exchange == payload.exchange,
                    Candle.symbol == payload.symbol,
                    Candle.interval == payload.interval,
                    Candle.open_time == payload.open_time,
                )
                .values(
                    close_time=payload.close_time,
                    open=payload.open,
                    high=payload.high,
                    low=payload.low,
                    close=payload.close,
                    volume=payload.volume,
                    quote_volume=payload.quote_volume,
                    trade_count=payload.trade_count,
                )
            )
            await session.execute(stmt)


def _quantized_equal(a: Decimal, b: Decimal) -> bool:
    return a.quantize(_DB_SCALE) == b.quantize(_DB_SCALE)


def _matches(stored: StoredDailyCandle, official: CandleClosedPayload) -> bool:
    """True when the stored bar already equals the official bar at DB scale."""
    return (
        _quantized_equal(stored.open, official.open)
        and _quantized_equal(stored.high, official.high)
        and _quantized_equal(stored.low, official.low)
        and _quantized_equal(stored.close, official.close)
        and _quantized_equal(stored.volume, official.volume)
        and _quantized_equal(stored.quote_volume, official.quote_volume)
        and stored.trade_count == official.trade_count
        and stored.close_time == official.close_time
    )


class AlpacaEodFinalizer:
    """Post-close official daily-bar finalization for the equity lane.

    Same lifecycle shape as the other market-data ingesters:
    ``await start()`` spawns the loop task, ``await stop()`` cancels it
    and closes the HTTP client. Test seams: ``transport``, ``now_fn``,
    and ``store``.
    """

    def __init__(
        self,
        *,
        api_key_id: str,
        api_secret_key: str,
        symbols: list[str],
        nats_bus: NatsBus,
        trading_env: Literal["live", "paper", "backtest", "shadow"],
        base_url: str = ALPACA_DATA_URL,
        feed: str = "sip",
        adjustment: str = "raw",
        finalize_delay_minutes: float = 20.0,
        check_interval_s: float = 300.0,
        request_timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
        now_fn: Callable[[], datetime] | None = None,
        store: DailyCandleStore | None = None,
    ) -> None:
        self._api_key_id = api_key_id
        self._api_secret_key = api_secret_key
        self._symbols = symbols
        self._nats_bus = nats_bus
        self._trading_env = trading_env
        self._base_url = base_url.rstrip("/")
        self._feed = feed
        self._adjustment = adjustment
        self._finalize_delay = timedelta(minutes=finalize_delay_minutes)
        self._check_interval_s = check_interval_s
        self._request_timeout_s = request_timeout_s
        self._transport = transport
        self._now_fn = now_fn
        self._exchange = "alpaca"
        self._interval = "1d"
        self._calendar = get_calendar(self._exchange)
        self._store: DailyCandleStore = store if store is not None else DbDailyCandleStore(exchange=self._exchange)
        self._client: httpx.AsyncClient | None = None
        self._task: asyncio.Task[None] | None = None
        self._running = False
        # Trading dates already finalized in this process (bounded memo).
        self._finalized: set[date] = set()

    def _now(self) -> datetime:
        return self._now_fn() if self._now_fn is not None else get_clock().now()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Spawn the finalization loop. Idempotent."""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop(), name="alpaca-eod-finalizer")
        logger.info(
            "alpaca_eod_finalizer_started",
            symbols=len(self._symbols),
            finalize_delay_minutes=self._finalize_delay.total_seconds() / 60,
        )

    async def stop(self) -> None:
        """Cancel the loop and close the HTTP client. Idempotent."""
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 — shutdown swallow
                pass
            self._task = None
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        logger.info("alpaca_eod_finalizer_stopped")

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            client_kwargs: dict[str, Any] = {
                "base_url": self._base_url,
                "timeout": self._request_timeout_s,
                "headers": {
                    "APCA-API-KEY-ID": self._api_key_id,
                    "APCA-API-SECRET-KEY": self._api_secret_key,
                },
            }
            if self._transport is not None:
                client_kwargs["transport"] = self._transport
            self._client = httpx.AsyncClient(**client_kwargs)
        return self._client

    # ------------------------------------------------------------------
    # Scheduling
    # ------------------------------------------------------------------

    def _last_finalizable_session(self, now: datetime) -> TradingSession | None:
        """Most recent session with ``close_at + finalize_delay <= now``."""
        local_date = now.astimezone(_NY_TZ).date()
        for days_back in range(_MAX_LOOKBACK_DAYS + 1):
            session = self._calendar.session_on(local_date - timedelta(days=days_back))
            if session is not None and session.close_at + self._finalize_delay <= now:
                return session
        return None

    async def _run_loop(self) -> None:
        clock = get_clock()
        try:
            while self._running:
                try:
                    now = self._now()
                    session = self._last_finalizable_session(now)
                    if session is not None and session.trading_date not in self._finalized:
                        await self.finalize_session(session)
                        self._mark_finalized(session.trading_date)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    # Transient failure (network, DB): retry on the next tick
                    # — the date is only memoized after a successful pass.
                    logger.exception("alpaca_eod_finalize_failed")
                await clock.sleep(self._check_interval_s)
        except asyncio.CancelledError:
            logger.debug("alpaca_eod_loop_cancelled")

    def _mark_finalized(self, trading_date: date) -> None:
        self._finalized.add(trading_date)
        if len(self._finalized) > _FINALIZED_MEMO_KEEP * 3:
            self._finalized = set(sorted(self._finalized)[-_FINALIZED_MEMO_KEEP:])

    # ------------------------------------------------------------------
    # Finalization
    # ------------------------------------------------------------------

    async def finalize_session(self, session: TradingSession) -> None:
        """Fetch the official daily bars for one session and reconcile."""
        expected_open = datetime.combine(session.trading_date, time(0, 0), tzinfo=_NY_TZ).astimezone(UTC)
        symbols = [s for s in self._symbols if _is_nats_safe_symbol(s)]
        if not symbols:
            return

        official = await self._fetch_official_daily(symbols, session, expected_open)
        stored = await self._store.fetch(open_time=expected_open)
        clock = get_clock()

        inserted = updated = unchanged = 0
        for symbol, payload in official.items():
            existing = stored.get(symbol)
            if existing is None:
                try:
                    await self._store.insert(payload, created_at=clock.now())
                except IntegrityError:
                    # The live poller's grace-tail write landed between our
                    # fetch and this insert; it also published the event.
                    logger.info("alpaca_eod_insert_race_poller_won", symbol=symbol)
                    continue
                inserted += 1
                await self._publish(payload)
            elif not _matches(existing, payload):
                await self._store.update(payload)
                updated += 1
                await self._publish(payload)
            else:
                unchanged += 1

        missing = sorted(set(symbols) - set(official))
        if missing:
            logger.warning(
                "alpaca_eod_bars_missing",
                trading_date=session.trading_date.isoformat(),
                symbols=missing,
            )
        logger.info(
            "alpaca_eod_finalized",
            trading_date=session.trading_date.isoformat(),
            inserted=inserted,
            updated=updated,
            unchanged=unchanged,
            missing=len(missing),
            early_close=session.is_early_close,
        )

    async def _fetch_official_daily(
        self,
        symbols: list[str],
        session: TradingSession,
        expected_open: datetime,
    ) -> dict[str, CandleClosedPayload]:
        """Official 1Day bars for the session, keyed by symbol."""
        client = self._ensure_client()
        official: dict[str, CandleClosedPayload] = {}
        page_token: str | None = None
        for _ in range(_MAX_PAGES):
            params: dict[str, Any] = {
                "symbols": ",".join(symbols),
                "timeframe": "1Day",
                "start": _rfc3339(expected_open),
                "end": _rfc3339(session.close_at),
                "limit": 10_000,
                "adjustment": self._adjustment,
                "feed": self._feed,
                "sort": "asc",
            }
            if page_token is not None:
                params["page_token"] = page_token

            resp = await client.get("/v2/stocks/bars", params=params)
            resp.raise_for_status()
            body: dict[str, Any] = resp.json()

            bars_by_symbol: dict[str, list[dict[str, Any]]] = body.get("bars") or {}
            for symbol, raw_bars in bars_by_symbol.items():
                for raw in raw_bars or []:
                    try:
                        payload = _from_alpaca_bar(
                            raw,
                            symbol=symbol,
                            interval=self._interval,
                            exchange=self._exchange,
                            calendar=self._calendar,
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "alpaca_eod_bar_parse_failed",
                            symbol=symbol,
                            error=str(exc),
                        )
                        continue
                    if payload.open_time != expected_open:
                        logger.warning(
                            "alpaca_eod_unexpected_bar_timestamp",
                            symbol=symbol,
                            got=payload.open_time.isoformat(),
                            expected=expected_open.isoformat(),
                        )
                        continue
                    official[symbol] = payload

            page_token = body.get("next_page_token")
            if page_token is None:
                break
        return official

    async def _publish(self, payload: CandleClosedPayload) -> None:
        """Publish the finalized bar on the standard candle subject."""
        subject = Subjects.CANDLE_CLOSED.format(symbol=payload.symbol, interval=payload.interval)
        envelope = EventEnvelope.create(
            event_type="market.candle.closed",
            source="market-data-svc",
            environment=self._trading_env,
            payload=payload.model_dump(mode="json"),
        )
        try:
            await self._nats_bus.publish_event(subject, envelope)
        except Exception:
            logger.exception(
                "alpaca_eod_publish_error",
                symbol=payload.symbol,
                interval=payload.interval,
            )
