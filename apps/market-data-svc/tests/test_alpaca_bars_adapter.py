"""Unit tests for AlpacaBarsAdapter (equities roadmap E1.1 + E1.2).

Pins the delayed-by-design ingestion contract for the $0 equity lane:

* Alpaca bar JSON maps into ``CandleClosedPayload`` with
  ``exchange='alpaca'``, ``quote_volume = volume × vwap``, intraday
  ``close_time = t + interval`` and daily ``close_time = session close``
  (early closes included, via the E0 market calendar).
* A bar is emitted only once its close_time has crossed the delayed
  edge (``now − sip_delay``) — the still-forming bar and anything
  inside the SIP restriction window are never published.
* The request window resumes from the hydrated per-symbol cursor
  (``last stored open_time + 1s``) so restarts neither re-publish nor
  gap; in-memory dedup filters bars at or before the cursor.
* Polling is session-gated: weekends/holidays issue zero HTTP calls;
  a post-close grace tail lets the last bars of the day (incl. the
  daily bar, which closes exactly at the session close) land.
* NATS-unsafe tickers (``BRK.B``) are excluded from requests — the
  candle subject embeds the symbol as one token.
* Pagination follows ``next_page_token``; HTTP errors degrade health
  without crashing the stream.

Market time is pinned via the ``now_fn`` seam (known 2026 NYSE
sessions), while pacing uses the real WallClock with tiny poll
intervals so the stream yields control to asyncio between polls.
All HTTP I/O runs through ``httpx.MockTransport``.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from market_data_svc.adapters.alpaca import (
    AlpacaBarsAdapter,
    _from_alpaca_bar,
    _is_nats_safe_symbol,
    _rfc3339,
)

from platform_events.payloads.market import CandleClosedPayload
from platform_models import get_calendar

# Known 2026 NYSE facts used throughout (EDT: UTC-4, EST: UTC-5):
#   Mon 2026-07-13 — regular session 13:30-20:00 UTC
#   Fri 2026-07-10 — regular session 13:30-20:00 UTC
#   Sat 2026-07-11 — closed
#   Fri 2026-11-27 — day after Thanksgiving, early close 13:00 EST = 18:00 UTC
_MONDAY_RTH = datetime(2026, 7, 13, 15, 0, tzinfo=UTC)
_SATURDAY = datetime(2026, 7, 11, 15, 0, tzinfo=UTC)

_CALENDAR = get_calendar("alpaca")


def _bar(t: str, *, c: float = 211.7, v: int = 1_000, n: int = 50, vw: float = 211.55) -> dict[str, Any]:
    """One Alpaca bar object in wire format."""
    return {"t": t, "o": 211.2, "h": 212.0, "l": 210.9, "c": c, "v": v, "n": n, "vw": vw}


async def _empty_loader(interval: str) -> dict[str, datetime]:
    return {}


def _make_adapter(
    handler: Any,
    *,
    now: datetime,
    poll_interval_s: float = 0.03,
    **overrides: Any,
) -> tuple[AlpacaBarsAdapter, dict[str, datetime]]:
    """Adapter with pinned market time, mock transport, and no-DB hydration."""
    holder: dict[str, datetime] = {"now": now}
    kwargs: dict[str, Any] = {
        "api_key_id": "test-key",
        "api_secret_key": "test-secret",
        "poll_interval_s": poll_interval_s,
        "closed_market_poll_interval_s": poll_interval_s,
        "transport": httpx.MockTransport(handler),
        "now_fn": lambda: holder["now"],
        "latest_open_times_loader": _empty_loader,
    }
    kwargs.update(overrides)
    return AlpacaBarsAdapter(**kwargs), holder


async def _finish(adapter: AlpacaBarsAdapter, task: asyncio.Task) -> None:
    """Disconnect and reap the streaming task (mirrors the Binance tests)."""
    await adapter.disconnect()
    try:
        await asyncio.wait_for(task, timeout=1.0)
    except TimeoutError:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, RuntimeError, GeneratorExit):
            pass


async def _drive(
    adapter: AlpacaBarsAdapter,
    *,
    symbols: list[str],
    intervals: list[str],
    duration_s: float,
) -> list[CandleClosedPayload]:
    """Run the streaming generator for *duration_s* and collect candles."""
    yielded: list[CandleClosedPayload] = []

    async def _runner() -> None:
        async for candle in adapter.stream_candles(symbols, intervals):
            yielded.append(candle)

    task = asyncio.create_task(_runner())
    try:
        await asyncio.sleep(duration_s)
    finally:
        await _finish(adapter, task)
    return yielded


# ----------------------------------------------------------------------
# Pure helpers
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_nats_safe_symbol_accepts_plain_tickers_only() -> None:
    assert _is_nats_safe_symbol("AAPL")
    assert _is_nats_safe_symbol("BRK")
    # Dots and dashes would shift NATS candle-subject tokens.
    assert not _is_nats_safe_symbol("BRK.B")
    assert not _is_nats_safe_symbol("BTC-USDT")
    assert not _is_nats_safe_symbol("aapl")
    assert not _is_nats_safe_symbol("")


@pytest.mark.unit
def test_rfc3339_uses_z_suffix() -> None:
    assert _rfc3339(datetime(2026, 7, 13, 14, 44, tzinfo=UTC)) == "2026-07-13T14:44:00Z"


@pytest.mark.unit
def test_from_alpaca_bar_maps_intraday_fields() -> None:
    payload = _from_alpaca_bar(
        _bar("2026-07-13T14:00:00Z"),
        symbol="AAPL",
        interval="1h",
        exchange="alpaca",
        calendar=_CALENDAR,
    )

    assert isinstance(payload, CandleClosedPayload)
    assert payload.symbol == "AAPL"
    assert payload.exchange == "alpaca"
    assert payload.open == Decimal("211.2")
    assert payload.high == Decimal("212.0")
    assert payload.low == Decimal("210.9")
    assert payload.close == Decimal("211.7")
    assert payload.volume == Decimal("1000")
    # quote_volume = volume × vwap (Alpaca bars carry ``vw``).
    assert payload.quote_volume == Decimal("1000") * Decimal("211.55")
    assert payload.trade_count == 50
    assert payload.open_time == datetime(2026, 7, 13, 14, 0, tzinfo=UTC)
    assert payload.close_time == datetime(2026, 7, 13, 15, 0, tzinfo=UTC)


@pytest.mark.unit
def test_from_alpaca_bar_daily_close_is_session_close() -> None:
    # Daily bars are timestamped midnight America/New_York (04:00Z in EDT).
    payload = _from_alpaca_bar(
        _bar("2026-07-10T04:00:00Z"),
        symbol="AAPL",
        interval="1d",
        exchange="alpaca",
        calendar=_CALENDAR,
    )
    assert payload.open_time == datetime(2026, 7, 10, 4, 0, tzinfo=UTC)
    assert payload.close_time == datetime(2026, 7, 10, 20, 0, tzinfo=UTC)


@pytest.mark.unit
def test_from_alpaca_bar_daily_early_close() -> None:
    # Day after Thanksgiving 2026: 13:00 EST close = 18:00 UTC.
    payload = _from_alpaca_bar(
        _bar("2026-11-27T05:00:00Z"),
        symbol="AAPL",
        interval="1d",
        exchange="alpaca",
        calendar=_CALENDAR,
    )
    assert payload.close_time == datetime(2026, 11, 27, 18, 0, tzinfo=UTC)


@pytest.mark.unit
def test_from_alpaca_bar_daily_on_non_trading_day_raises() -> None:
    with pytest.raises(ValueError, match="not a trading day"):
        _from_alpaca_bar(
            _bar("2026-07-11T04:00:00Z"),  # Saturday
            symbol="AAPL",
            interval="1d",
            exchange="alpaca",
            calendar=_CALENDAR,
        )


@pytest.mark.unit
def test_polling_window_matrix() -> None:
    handler_never_called = None
    adapter, _ = _make_adapter(handler_never_called, now=_MONDAY_RTH)
    edge = lambda now: now - adapter._sip_delay  # noqa: E731 — test shorthand

    inside_rth = _MONDAY_RTH
    assert adapter._in_polling_window(_CALENDAR, inside_rth, edge(inside_rth))

    # Post-close: edge still inside the session until close+16m …
    just_after_close = datetime(2026, 7, 13, 20, 10, tzinfo=UTC)
    assert adapter._in_polling_window(_CALENDAR, just_after_close, edge(just_after_close))
    # … then the grace tail keeps polling until close+16m+30m …
    grace_tail = datetime(2026, 7, 13, 20, 40, tzinfo=UTC)
    assert adapter._in_polling_window(_CALENDAR, grace_tail, edge(grace_tail))
    # … and the evening is quiet.
    evening = datetime(2026, 7, 13, 21, 0, tzinfo=UTC)
    assert not adapter._in_polling_window(_CALENDAR, evening, edge(evening))

    # Pre-open Monday and the weekend are quiet.
    pre_open = datetime(2026, 7, 13, 13, 0, tzinfo=UTC)
    assert not adapter._in_polling_window(_CALENDAR, pre_open, edge(pre_open))
    assert not adapter._in_polling_window(_CALENDAR, _SATURDAY, edge(_SATURDAY))


# ----------------------------------------------------------------------
# Streaming behaviour
# ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
async def test_outbound_request_shape_and_auth_headers() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"bars": {}, "next_page_token": None})

    adapter, _ = _make_adapter(handler, now=_MONDAY_RTH)
    await adapter.connect()
    await _drive(adapter, symbols=["AAPL", "MSFT"], intervals=["1h"], duration_s=0.1)

    assert requests, "no HTTP request was issued during RTH"
    request = requests[0]
    assert request.url.path == "/v2/stocks/bars"
    params = request.url.params
    assert params["symbols"] == "AAPL,MSFT"
    assert params["timeframe"] == "1Hour"
    assert params["feed"] == "sip"
    assert params["adjustment"] == "raw"
    assert params["sort"] == "asc"
    assert params["limit"] == "10000"
    # Window ends at the delayed edge: now − 16 min, never fresher.
    assert params["end"] == "2026-07-13T14:44:00Z"
    assert request.headers["APCA-API-KEY-ID"] == "test-key"
    assert request.headers["APCA-API-SECRET-KEY"] == "test-secret"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_bar_emitted_only_after_close_time_crosses_delayed_edge() -> None:
    completed = _bar("2026-07-13T13:00:00Z", c=100.0)  # closes 14:00 — behind the edge
    still_delayed = _bar("2026-07-13T14:00:00Z", c=101.0)  # closes 15:00 — inside SIP window

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"bars": {"AAPL": [completed, still_delayed]}, "next_page_token": None})

    adapter, holder = _make_adapter(handler, now=datetime(2026, 7, 13, 15, 10, tzinfo=UTC))
    await adapter.connect()

    yielded: list[CandleClosedPayload] = []

    async def _runner() -> None:
        async for candle in adapter.stream_candles(["AAPL"], ["1h"]):
            yielded.append(candle)

    task = asyncio.create_task(_runner())
    await asyncio.sleep(0.12)
    # Phase 1: edge = 14:54 → only the 13:00 bar (closed 14:00) is out.
    assert [str(c.close) for c in yielded] == ["100.0"]

    # Phase 2: advance to 15:20 → edge 15:04 → the 14:00 bar completes.
    holder["now"] = datetime(2026, 7, 13, 15, 20, tzinfo=UTC)
    await asyncio.sleep(0.12)
    await _finish(adapter, task)

    assert [str(c.close) for c in yielded] == ["100.0", "101.0"], "each bar exactly once, in order"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_cursor_hydration_sets_window_start_and_dedups() -> None:
    """Window starts at last stored open_time + 1s; bars at/behind it are filtered."""
    last_stored = datetime(2026, 7, 13, 14, 0, tzinfo=UTC)

    async def loader(interval: str) -> dict[str, datetime]:
        return {"AAPL": last_stored}

    requests: list[httpx.Request] = []
    duplicate = _bar("2026-07-13T14:00:00Z", c=100.0)  # == cursor → must be filtered
    fresh = _bar("2026-07-13T15:00:00Z", c=101.0)  # closes 16:00 ≤ edge → emit

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"bars": {"AAPL": [duplicate, fresh]}, "next_page_token": None})

    adapter, _ = _make_adapter(
        handler,
        now=datetime(2026, 7, 13, 16, 30, tzinfo=UTC),
        latest_open_times_loader=loader,
    )
    await adapter.connect()
    yielded = await _drive(adapter, symbols=["AAPL"], intervals=["1h"], duration_s=0.15)

    assert requests[0].url.params["start"] == "2026-07-13T14:00:01Z"
    assert [str(c.close) for c in yielded] == ["101.0"], "cursor bar re-served by the API must not re-emit"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_closed_market_issues_no_http_calls() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json={"bars": {}, "next_page_token": None})

    adapter, _ = _make_adapter(handler, now=_SATURDAY)
    await adapter.connect()
    yielded = await _drive(adapter, symbols=["AAPL"], intervals=["1h", "1d"], duration_s=0.15)

    assert calls["n"] == 0, "Saturday must be network-silent"
    assert yielded == []


@pytest.mark.asyncio
@pytest.mark.unit
async def test_daily_bar_held_until_session_close_plus_delay() -> None:
    """The in-progress daily bar is never published mid-session; it lands in the grace tail."""
    daily = _bar("2026-07-13T04:00:00Z", c=250.0)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"bars": {"AAPL": [daily]}, "next_page_token": None})

    adapter, holder = _make_adapter(handler, now=datetime(2026, 7, 13, 19, 0, tzinfo=UTC))
    await adapter.connect()

    yielded: list[CandleClosedPayload] = []

    async def _runner() -> None:
        async for candle in adapter.stream_candles(["AAPL"], ["1d"]):
            yielded.append(candle)

    task = asyncio.create_task(_runner())
    await asyncio.sleep(0.12)
    assert yielded == [], "daily bar must not be published during the session"

    # 20:20 → edge 20:04 has crossed the 20:00 close (grace-tail poll).
    holder["now"] = datetime(2026, 7, 13, 20, 20, tzinfo=UTC)
    await asyncio.sleep(0.12)
    await _finish(adapter, task)

    assert len(yielded) == 1
    assert yielded[0].interval == "1d"
    assert yielded[0].close_time == datetime(2026, 7, 13, 20, 0, tzinfo=UTC)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pagination_follows_next_page_token() -> None:
    requests: list[httpx.Request] = []
    first = _bar("2026-07-13T13:00:00Z", c=100.0)
    second = _bar("2026-07-13T14:00:00Z", c=101.0)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if "page_token" not in request.url.params:
            return httpx.Response(200, json={"bars": {"AAPL": [first]}, "next_page_token": "tok-1"})
        return httpx.Response(200, json={"bars": {"AAPL": [second]}, "next_page_token": None})

    adapter, _ = _make_adapter(handler, now=datetime(2026, 7, 13, 15, 30, tzinfo=UTC), poll_interval_s=1.0)
    await adapter.connect()
    yielded = await _drive(adapter, symbols=["AAPL"], intervals=["1h"], duration_s=0.15)

    assert [str(c.close) for c in yielded] == ["100.0", "101.0"]
    assert len(requests) >= 2
    assert requests[1].url.params["page_token"] == "tok-1"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_malformed_bar_is_skipped_others_still_emit() -> None:
    broken = {"t": "2026-07-13T13:00:00Z", "o": 1.0}  # missing h/l/c/v/n/vw
    good = _bar("2026-07-13T14:00:00Z", c=102.0)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"bars": {"AAPL": [broken, good]}, "next_page_token": None})

    adapter, _ = _make_adapter(handler, now=datetime(2026, 7, 13, 15, 30, tzinfo=UTC))
    await adapter.connect()
    yielded = await _drive(adapter, symbols=["AAPL"], intervals=["1h"], duration_s=0.12)

    assert [str(c.close) for c in yielded] == ["102.0"]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_nats_unsafe_symbol_excluded_from_request() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"bars": {}, "next_page_token": None})

    adapter, _ = _make_adapter(handler, now=_MONDAY_RTH)
    await adapter.connect()
    await _drive(adapter, symbols=["AAPL", "BRK.B"], intervals=["1h"], duration_s=0.1)

    assert requests, "expected at least one request"
    assert requests[0].url.params["symbols"] == "AAPL"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_http_error_is_swallowed_and_health_degrades() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"message": "subscription does not permit querying recent SIP data"})

    adapter, _ = _make_adapter(handler, now=_MONDAY_RTH)
    await adapter.connect()

    yielded: list[CandleClosedPayload] = []

    async def _runner() -> None:
        async for candle in adapter.stream_candles(["AAPL"], ["1h"]):
            yielded.append(candle)

    task = asyncio.create_task(_runner())
    await asyncio.sleep(0.15)
    health = await adapter.get_health()  # query while still connected
    await _finish(adapter, task)

    assert yielded == []
    assert health["exchange"] == "alpaca"
    assert health["status"] in {"degraded", "down"}, health
    assert health["error_rate_1m"] >= 0.5
    assert health["market_session"] == "open"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_disconnected_health_reports_down_with_session_state() -> None:
    adapter, _ = _make_adapter(None, now=_SATURDAY)
    health = await adapter.get_health()
    assert health["status"] == "down"
    assert health["market_session"] == "closed"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_stream_candles_before_connect_raises() -> None:
    adapter, _ = _make_adapter(None, now=_MONDAY_RTH)
    with pytest.raises(RuntimeError):
        async for _ in adapter.stream_candles(["AAPL"], ["1h"]):
            pytest.fail("no candle should have been yielded")
