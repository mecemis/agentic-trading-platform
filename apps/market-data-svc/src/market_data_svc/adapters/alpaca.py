"""Alpaca US-equity bars REST adapter for market-data-svc (E1.1 + E1.2).

Polls Alpaca Market Data v2 ``GET /v2/stocks/bars`` (data.alpaca.markets)
for the configured equity universe and yields each completed bar exactly
once as a ``CandleClosedPayload`` with ``exchange='alpaca'`` — the same
eventing path as crypto candles, so persistence, NATS publishing,
features, and charts light up unchanged.

Free-tier ("$0/month") constraints shape the design (zero-cost plan
``docs/plans/2026-07-13-us-equities-zero-cost-plan.md``):

* **Delayed-by-design** — the free SIP historical feed refuses queries
  into the last ~15 minutes. Every request window ends at
  ``now − sip_delay`` (default 16 min) and a bar is only emitted once
  its *close_time* is at or before that delayed edge, so a partial
  (still-forming) bar is never published. Equity bars land ~16-17 min
  after they close; the dashboard badges this (E2.2).
* **Session-aware polling** — polls run only while the wall clock or
  the delayed edge is inside an NYSE session (via
  ``platform_models.get_calendar('alpaca')``), plus a short post-close
  grace tail so the final bars of the day — including the daily bar —
  still land. Nights, weekends, and NYSE holidays issue zero HTTP calls.
* **Batched fetches** — one request carries every symbol
  (``symbols=AAPL,MSFT,...``), paginated via ``next_page_token``, so a
  ~30-name universe costs ~2 requests per poll cycle against the
  200 req/min free budget.

Semantics pinned here (roadmap decisions log, 2026-07-13):

* ``adjustment=raw`` — the live candle store keeps venue-true prices;
  research consumes split/dividend-adjusted bars at load time (E3.4).
  Storing adjusted bars would silently rewrite history on every
  corporate action.
* ``open_time`` is Alpaca's bar timestamp ``t`` verbatim (midnight ET
  for daily bars). ``close_time`` is ``t + interval`` for intraday bars
  and the **session close** (early closes included) for daily bars —
  the instant the bar becomes final and therefore emittable.
* ``quote_volume`` = ``volume × vwap`` (Alpaca bars carry ``vw``);
  ``trade_count`` comes from ``n``.
* Extended-hours trades appear in intraday bars exactly as Alpaca
  returns them; the window math sweeps them up on the next in-session
  poll cycle.
* Symbols must be NATS-subject-safe (``[A-Z0-9]+``): the candle subject
  is ``market.candle.closed.{symbol}.{interval}`` and a dotted ticker
  (``BRK.B``) would shift subject tokens for every subscriber. Unsafe
  tickers are skipped with a warning until a symbol mapping exists.

Restart behaviour: on stream start the adapter hydrates its per-
``(symbol, interval)`` cursor from ``MAX(open_time)`` in the candle
store (fail-soft), so a restart neither re-publishes bars it already
stored nor leaves a gap — the poll window is
``[last_stored_open_time + 1s, now − sip_delay]``.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from market_data_svc.candle_query import fetch_latest_open_times
from platform_config import get_clock
from platform_config.database import get_session
from platform_events.payloads.market import CandleClosedPayload
from platform_models import MarketCalendar, get_calendar
from platform_observability import get_logger

logger = get_logger(__name__)

#: Public base URL for Alpaca Market Data v2 (shared by paper and live).
ALPACA_DATA_URL = "https://data.alpaca.markets"

#: Alpaca timeframe strings per platform interval. Only the intervals the
#: equity lane ingests (roadmap E1.1: 1d + 1h, 5m chart-only) are mapped;
#: anything else is rejected loudly rather than guessed.
_TIMEFRAME_BY_INTERVAL: dict[str, str] = {
    "1d": "1Day",
    "1h": "1Hour",
    "5m": "5Min",
}

_INTERVAL_DURATION: dict[str, timedelta] = {
    "1d": timedelta(days=1),
    "1h": timedelta(hours=1),
    "5m": timedelta(minutes=5),
}

#: Max bars per page (Alpaca's documented ceiling for /v2/stocks/bars).
_BARS_PAGE_LIMIT: int = 10_000

#: Upper bound on pagination follow-ups within one poll cycle. A normal
#: cycle needs 1-2 pages; hitting this cap means something is off (huge
#: catch-up window) and the remainder is deferred to the next cycle.
_MAX_PAGES_PER_CYCLE: int = 40

#: NATS-subject-safe ticker: the candle subject embeds the raw symbol as
#: one token, so dots/dashes are not allowed (see module docstring).
_NATS_SAFE_SYMBOL = re.compile(r"[A-Z0-9]+")

#: Step between the last stored bar's open_time and the next request
#: window start (Alpaca's start/end bounds are inclusive on ``t``).
_CURSOR_STEP = timedelta(seconds=1)

_NY_TZ = ZoneInfo("America/New_York")

#: Health classification thresholds — same sliding-window scheme as
#: ``BinanceKlinesAdapter`` so operators read both adapters identically.
_HEALTH_WINDOW: int = 20
_DEGRADED_ERROR_RATE: float = 0.2
_DOWN_ERROR_RATE: float = 0.5


def _is_nats_safe_symbol(symbol: str) -> bool:
    """True when *symbol* can be embedded as one NATS subject token."""
    return _NATS_SAFE_SYMBOL.fullmatch(symbol) is not None


def _rfc3339(at: datetime) -> str:
    """Format an aware datetime the way Alpaca's API expects."""
    return at.isoformat().replace("+00:00", "Z")


def _from_alpaca_bar(
    raw: dict[str, Any],
    *,
    symbol: str,
    interval: str,
    exchange: str,
    calendar: MarketCalendar,
) -> CandleClosedPayload:
    """Convert one Alpaca bar object into a ``CandleClosedPayload``.

    Alpaca bars are JSON objects::

        {"t": "2026-07-10T13:30:00Z", "o": 211.2, "h": 212.0, "l": 210.9,
         "c": 211.7, "v": 1234567, "n": 9876, "vw": 211.55}

    Daily bars are timestamped at midnight America/New_York; their
    close_time is the session close for that trading date (early closes
    included). Raises ``ValueError`` for a daily bar on a non-trading
    date — that indicates broken upstream data, not a mappable bar.
    """
    open_time = datetime.fromisoformat(raw["t"].replace("Z", "+00:00"))
    if interval == "1d":
        trading_date = open_time.astimezone(_NY_TZ).date()
        session = calendar.session_on(trading_date)
        if session is None:
            raise ValueError(f"daily bar dated {trading_date.isoformat()} is not a trading day")
        close_time = session.close_at
    else:
        close_time = open_time + _INTERVAL_DURATION[interval]

    volume = Decimal(str(raw["v"]))
    vwap = Decimal(str(raw["vw"]))
    return CandleClosedPayload(
        symbol=symbol,
        interval=interval,
        open=Decimal(str(raw["o"])),
        high=Decimal(str(raw["h"])),
        low=Decimal(str(raw["l"])),
        close=Decimal(str(raw["c"])),
        volume=volume,
        quote_volume=volume * vwap,
        trade_count=int(raw["n"]),
        open_time=open_time,
        close_time=close_time,
        exchange=exchange,
    )


async def _load_latest_open_times_from_db(exchange: str, interval: str) -> dict[str, datetime]:
    """Default cursor hydration: ``MAX(open_time)`` per symbol from the DB."""
    async with get_session() as session:
        return await fetch_latest_open_times(session, exchange=exchange, interval=interval)


class AlpacaBarsAdapter:
    """Delay-aware, session-gated implementation of ``ExchangeDataAdapter``.

    Same lifecycle surface as ``BinanceKlinesAdapter``:

    * ``connect()`` / ``disconnect()`` — open/close the httpx client.
    * ``stream_candles(symbols, intervals)`` — infinite async iterator;
      hydrates per-pair cursors from the candle store, then polls the
      batched bars endpoint while the NYSE session (plus grace tail) is
      active, yielding each completed bar exactly once.
    * ``get_health()`` — ``healthy / degraded / down`` from the recent
      error rate, plus the current market-session state.

    Test seams: ``transport`` (httpx.MockTransport), ``now_fn`` (pin
    market time to a known session without faking asyncio sleeps), and
    ``latest_open_times_loader`` (cursor hydration without a DB).
    """

    def __init__(
        self,
        *,
        api_key_id: str,
        api_secret_key: str,
        base_url: str = ALPACA_DATA_URL,
        feed: str = "sip",
        adjustment: str = "raw",
        request_timeout_s: float = 10.0,
        poll_interval_s: float = 90.0,
        closed_market_poll_interval_s: float = 300.0,
        sip_delay_minutes: float = 16.0,
        post_close_grace_minutes: float = 30.0,
        initial_lookback_days: float = 5.0,
        max_pages_per_cycle: int = _MAX_PAGES_PER_CYCLE,
        transport: httpx.AsyncBaseTransport | None = None,
        now_fn: Callable[[], datetime] | None = None,
        latest_open_times_loader: Callable[[str], Awaitable[dict[str, datetime]]] | None = None,
    ) -> None:
        self._api_key_id = api_key_id
        self._api_secret_key = api_secret_key
        self._base_url = base_url.rstrip("/")
        self._feed = feed
        self._adjustment = adjustment
        self._request_timeout_s = request_timeout_s
        self._poll_interval_s = poll_interval_s
        self._closed_poll_interval_s = closed_market_poll_interval_s
        self._sip_delay = timedelta(minutes=sip_delay_minutes)
        self._post_close_grace = timedelta(minutes=post_close_grace_minutes)
        self._initial_lookback = timedelta(days=initial_lookback_days)
        self._max_pages_per_cycle = max_pages_per_cycle
        self._transport = transport
        self._now_fn = now_fn
        self._latest_open_times_loader = latest_open_times_loader
        self._exchange = "alpaca"
        self._client: httpx.AsyncClient | None = None
        self._connected = False
        # Per-interval, per-symbol open_time of the last emitted bar. The
        # request window starts just past the minimum of these cursors.
        self._last_open_time: dict[str, dict[str, datetime]] = {}
        # Warn-once registries so a misconfiguration logs once, not per poll.
        self._skipped_symbols: set[str] = set()
        self._warned_intervals: set[str] = set()
        # Sliding window of recent poll outcomes (1=ok, 0=error).
        self._recent_outcomes: list[int] = []
        self._last_latency_ms: int = 0

    @property
    def exchange(self) -> str:
        """The ``market_data.candles.exchange`` value this adapter writes."""
        return self._exchange

    def _now(self) -> datetime:
        return self._now_fn() if self._now_fn is not None else get_clock().now()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Open the HTTP client. Idempotent. Never logs key material."""
        if self._connected:
            return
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
        self._connected = True
        logger.info(
            "alpaca_bars_adapter_connected",
            base_url=self._base_url,
            feed=self._feed,
            adjustment=self._adjustment,
            has_credentials=bool(self._api_key_id and self._api_secret_key),
        )

    async def disconnect(self) -> None:
        """Close the HTTP client. Idempotent."""
        if not self._connected:
            return
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        self._connected = False
        logger.info("alpaca_bars_adapter_disconnected")

    # ------------------------------------------------------------------
    # Streaming
    # ------------------------------------------------------------------

    async def stream_candles(self, symbols: list[str], intervals: list[str]) -> AsyncIterator[CandleClosedPayload]:
        """Yield one ``CandleClosedPayload`` per newly-completed equity bar.

        Runs until the adapter is disconnected. Poll cycles happen only
        inside the session-plus-grace window; outside it the loop sleeps
        ``closed_market_poll_interval_s`` between calendar checks without
        touching the network.
        """
        if not self._connected:
            raise RuntimeError("AlpacaBarsAdapter.stream_candles called before connect()")

        clock = get_clock()
        calendar = get_calendar(self._exchange)

        for interval in intervals:
            cursors = self._last_open_time.setdefault(interval, {})
            cursors.update(await self._hydrate_cursors(interval))

        logger.info(
            "alpaca_bars_streaming_started",
            symbols=symbols,
            intervals=intervals,
            poll_interval_s=self._poll_interval_s,
            sip_delay_minutes=self._sip_delay.total_seconds() / 60,
        )

        while self._connected:
            now = self._now()
            delayed_edge = now - self._sip_delay
            if self._in_polling_window(calendar, now, delayed_edge):
                # Snapshot: the service may mutate the shared symbol list
                # between cycles (auto-tracking); iterate a copy.
                cycle_symbols = self._tradable_symbols(list(symbols))
                for interval in intervals:
                    async for candle in self._poll_interval(cycle_symbols, interval, delayed_edge, calendar):
                        yield candle
                await clock.sleep(self._poll_interval_s)
            else:
                await clock.sleep(self._closed_poll_interval_s)

    def _in_polling_window(self, calendar: MarketCalendar, now: datetime, delayed_edge: datetime) -> bool:
        """True when a poll can surface new bars.

        Three windows matter: (a) the session is live right now, (b) the
        delayed edge is still inside the session (bars from late in the
        day keep arriving up to ``sip_delay`` after the close), and (c) a
        short grace tail past the edge crossing the close — the last
        intraday bar and the daily bar close exactly *at* the session
        close, so they only become fetchable once the edge has moved past
        it.
        """
        if calendar.is_open(now) or calendar.is_open(delayed_edge):
            return True
        return delayed_edge - calendar.previous_session_close(delayed_edge) <= self._post_close_grace

    def _tradable_symbols(self, symbols: list[str]) -> list[str]:
        """Filter to NATS-subject-safe tickers, warning once per reject."""
        tradable: list[str] = []
        for symbol in symbols:
            if _is_nats_safe_symbol(symbol):
                tradable.append(symbol)
            elif symbol not in self._skipped_symbols:
                self._skipped_symbols.add(symbol)
                logger.warning(
                    "alpaca_symbol_skipped_not_nats_safe",
                    symbol=symbol,
                    reason="candle subject embeds the symbol as one token; dots/dashes would shift tokens",
                )
        return tradable

    async def _hydrate_cursors(self, interval: str) -> dict[str, datetime]:
        """Load ``MAX(open_time)`` per symbol from the candle store, fail-soft.

        On any failure the cursor map stays empty and symbols fall back to
        the ``initial_lookback`` window; already-stored bars would then be
        re-fetched and re-published once (persist dedups via ``uq_candle``),
        which is preferable to blocking ingestion on a DB hiccup.
        """
        try:
            if self._latest_open_times_loader is not None:
                return await self._latest_open_times_loader(interval)
            return await _load_latest_open_times_from_db(self._exchange, interval)
        except Exception:
            logger.exception("alpaca_cursor_hydration_failed", interval=interval)
            return {}

    async def _poll_interval(
        self,
        symbols: list[str],
        interval: str,
        delayed_edge: datetime,
        calendar: MarketCalendar,
    ) -> AsyncIterator[CandleClosedPayload]:
        """Fetch and yield all newly-completed bars for one interval."""
        timeframe = _TIMEFRAME_BY_INTERVAL.get(interval)
        if timeframe is None:
            if interval not in self._warned_intervals:
                self._warned_intervals.add(interval)
                logger.warning("alpaca_unsupported_interval", interval=interval)
            return
        if not symbols:
            return

        cursors = self._last_open_time.setdefault(interval, {})
        default_start = delayed_edge - self._initial_lookback
        window_start = min(
            (cursors[symbol] + _CURSOR_STEP) if symbol in cursors else default_start for symbol in symbols
        )
        if window_start >= delayed_edge:
            return

        clock = get_clock()
        page_token: str | None = None
        pages = 0
        while True:
            params: dict[str, Any] = {
                "symbols": ",".join(symbols),
                "timeframe": timeframe,
                "start": _rfc3339(window_start),
                "end": _rfc3339(delayed_edge),
                "limit": _BARS_PAGE_LIMIT,
                "adjustment": self._adjustment,
                "feed": self._feed,
                "sort": "asc",
            }
            if page_token is not None:
                params["page_token"] = page_token

            started = clock.now()
            try:
                assert self._client is not None  # connected ⇒ client exists
                resp = await self._client.get("/v2/stocks/bars", params=params)
                resp.raise_for_status()
                body: dict[str, Any] = resp.json()
            except Exception as exc:  # noqa: BLE001 — log + record, never crash the stream
                self._record_outcome(success=False)
                logger.warning(
                    "alpaca_bars_poll_failed",
                    interval=interval,
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
                return

            self._last_latency_ms = max(int((clock.now() - started).total_seconds() * 1000), 0)
            self._record_outcome(success=True)

            bars_by_symbol: dict[str, list[dict[str, Any]]] = body.get("bars") or {}
            for symbol, raw_bars in bars_by_symbol.items():
                last_seen = cursors.get(symbol)
                for raw in raw_bars or []:
                    try:
                        candle = _from_alpaca_bar(
                            raw,
                            symbol=symbol,
                            interval=interval,
                            exchange=self._exchange,
                            calendar=calendar,
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "alpaca_bar_parse_failed",
                            symbol=symbol,
                            interval=interval,
                            error=str(exc),
                        )
                        continue

                    # Never emit a bar that is still forming (or inside the
                    # SIP restriction window): completed means the bar's
                    # close_time has crossed the delayed edge.
                    if candle.close_time > delayed_edge:
                        continue
                    if last_seen is not None and candle.open_time <= last_seen:
                        continue

                    cursors[symbol] = candle.open_time
                    last_seen = candle.open_time
                    yield candle

            page_token = body.get("next_page_token")
            pages += 1
            if page_token is None:
                return
            if pages >= self._max_pages_per_cycle:
                logger.warning(
                    "alpaca_bars_pagination_capped",
                    interval=interval,
                    pages=pages,
                )
                return

    # ------------------------------------------------------------------
    # Health
    # ------------------------------------------------------------------

    def _record_outcome(self, *, success: bool) -> None:
        """Record one poll outcome in the sliding window."""
        self._recent_outcomes.append(1 if success else 0)
        if len(self._recent_outcomes) > _HEALTH_WINDOW:
            self._recent_outcomes = self._recent_outcomes[-_HEALTH_WINDOW:]

    def _error_rate(self) -> float:
        if not self._recent_outcomes:
            return 0.0
        errors = sum(1 for outcome in self._recent_outcomes if outcome == 0)
        return errors / len(self._recent_outcomes)

    async def get_health(self) -> dict[str, Any]:
        """Return adapter health derived from the recent error rate.

        Includes ``market_session`` so operators can tell "quiet because
        the market is closed" apart from "quiet because polling broke".
        """
        session_state = "open" if get_calendar(self._exchange).is_open(self._now()) else "closed"
        if not self._connected:
            return {
                "exchange": self._exchange,
                "status": "down",
                "latency_ms": 0,
                "error_rate_1m": 0.0,
                "market_session": session_state,
            }
        rate = self._error_rate()
        if rate >= _DOWN_ERROR_RATE:
            status = "down"
        elif rate >= _DEGRADED_ERROR_RATE:
            status = "degraded"
        else:
            status = "healthy"
        return {
            "exchange": self._exchange,
            "status": status,
            "latency_ms": self._last_latency_ms,
            "error_rate_1m": rate,
            "market_session": session_state,
        }
