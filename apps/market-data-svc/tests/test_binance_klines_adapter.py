"""Unit tests for BinanceKlinesAdapter.

Pins the contract that the supervised testnet milestone depends on:

* Each Binance kline row maps cleanly into a ``CandleClosedPayload``
  with the platform's dashed symbol and full Decimal precision.
* The still-open candle (``close_time`` in the future) is filtered
  out of every poll. Without this, downstream feature/regime/strategy
  services would be fed a partial bar and trigger look-ahead-bias DLQ.
* A repeated poll yielding the same closed candle does NOT re-emit it.
* Symbol normalization on the OUTBOUND request uses Binance's flat
  form (``BTCUSDT``); the published payload uses the dashed form.
* Error handling: a transport / HTTP error is caught, logged, and
  classified into the health window — it does NOT crash the stream.

Tests use the real ``WallClock`` plus a small ``poll_interval_s`` so the
adapter naturally yields control to asyncio between polls (the
SimulationClock ``sleep`` is non-yielding and would starve the test
harness). All HTTP I/O is intercepted via ``httpx.MockTransport``.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from market_data_svc.adapters.binance import (
    BINANCE_FAPI_MAINNET,
    BINANCE_FAPI_TESTNET,
    BinanceKlinesAdapter,
    _from_binance_kline,
    _to_binance_symbol,
)

from platform_events.payloads.market import CandleClosedPayload

# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------


def _kline_row(
    *,
    open_time: datetime,
    close_time: datetime,
    o: str = "70000.00",
    h: str = "70100.00",
    l: str = "69900.00",  # noqa: E741 — kline naming, "low"
    c: str = "70050.00",
    volume: str = "12.345",
    quote_volume: str = "864000.00",
    trades: int = 250,
) -> list[Any]:
    """Build one Binance kline row in the wire format Binance returns."""
    return [
        int(open_time.timestamp() * 1000),
        o,
        h,
        l,
        c,
        volume,
        int(close_time.timestamp() * 1000),
        quote_volume,
        trades,
        "0",  # taker_buy_volume — unused
        "0",  # taker_buy_quote_volume — unused
        "0",  # ignore
    ]


def _make_transport(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


async def _drive(
    adapter: BinanceKlinesAdapter,
    *,
    symbols: list[str],
    intervals: list[str],
    duration_s: float,
) -> list[CandleClosedPayload]:
    """Run the streaming generator for *duration_s* and collect candles.

    The runner exits cleanly via ``adapter.disconnect()`` flipping the
    outer ``while self._connected`` loop to False. No cancellation —
    cancellation interacts oddly with async generators and is
    irrelevant for what these tests cover.
    """
    yielded: list[CandleClosedPayload] = []

    async def _runner() -> None:
        async for candle in adapter.stream_candles(symbols, intervals):
            yielded.append(candle)

    task = asyncio.create_task(_runner())
    try:
        await asyncio.sleep(duration_s)
    finally:
        await adapter.disconnect()
        # Give the runner one event-loop tick to observe the disconnect
        # and finish its current iteration.
        try:
            await asyncio.wait_for(task, timeout=1.0)
        except TimeoutError:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, RuntimeError, GeneratorExit):
                pass
    return yielded


# ----------------------------------------------------------------------
# Pure helpers
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_to_binance_symbol_strips_dash() -> None:
    assert _to_binance_symbol("BTC-USDT") == "BTCUSDT"
    assert _to_binance_symbol("ETH-USDT") == "ETHUSDT"
    # No-op for already-flat symbols.
    assert _to_binance_symbol("BTCUSDT") == "BTCUSDT"


@pytest.mark.unit
def test_from_binance_kline_maps_all_fields() -> None:
    open_time = datetime(2026, 4, 27, 12, 59, 0, tzinfo=UTC)
    close_time = datetime(2026, 4, 27, 13, 0, 0, tzinfo=UTC)
    row = _kline_row(open_time=open_time, close_time=close_time)

    payload = _from_binance_kline(row, symbol="BTC-USDT", interval="1m", exchange="binance")

    assert isinstance(payload, CandleClosedPayload)
    assert payload.symbol == "BTC-USDT"  # dashed form preserved on output
    assert payload.interval == "1m"
    assert payload.exchange == "binance"
    assert str(payload.open) == "70000.00"
    assert str(payload.close) == "70050.00"
    assert payload.trade_count == 250
    assert payload.open_time == open_time
    assert payload.close_time == close_time


# ----------------------------------------------------------------------
# Streaming behaviour (real WallClock; small poll interval)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
async def test_outbound_request_uses_flat_symbol() -> None:
    """The HTTP request sends ``BTCUSDT`` even though we asked for ``BTC-USDT``."""
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(200, json=[])

    adapter = BinanceKlinesAdapter(
        poll_interval_s=0.05,
        transport=_make_transport(handler),
    )
    await adapter.connect()
    await _drive(adapter, symbols=["BTC-USDT"], intervals=["1m"], duration_s=0.15)

    assert "url" in captured, "no HTTP request was issued"
    assert "symbol=BTCUSDT" in captured["url"]
    assert "interval=1m" in captured["url"]
    assert "/fapi/v1/klines" in captured["url"]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_still_open_candle_is_filtered() -> None:
    """The candle whose close_time > now must NOT be yielded."""
    now = datetime.now(tz=UTC)
    closed = _kline_row(
        open_time=now - timedelta(minutes=2),
        close_time=now - timedelta(minutes=1),  # past — yield this
    )
    open_yet = _kline_row(
        open_time=now - timedelta(minutes=1),
        close_time=now + timedelta(hours=1),  # well in future — skip
        c="71111.11",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[closed, open_yet])

    adapter = BinanceKlinesAdapter(
        poll_interval_s=0.05,
        transport=_make_transport(handler),
    )
    await adapter.connect()
    yielded = await _drive(adapter, symbols=["BTC-USDT"], intervals=["1m"], duration_s=0.15)

    assert len(yielded) == 1
    assert str(yielded[0].close) == "70050.00"
    # close_time of yielded candle must be the past one we set
    assert yielded[0].close_time < datetime.now(tz=UTC)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_dedup_does_not_reemit_same_close_time() -> None:
    """Polling repeatedly with the same response yields the candle once."""
    now = datetime.now(tz=UTC)
    same_close = now - timedelta(minutes=1)
    row = _kline_row(
        open_time=now - timedelta(minutes=2),
        close_time=same_close,
    )

    poll_count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        poll_count["n"] += 1
        return httpx.Response(200, json=[row])

    adapter = BinanceKlinesAdapter(
        poll_interval_s=0.03,
        transport=_make_transport(handler),
    )
    await adapter.connect()
    yielded = await _drive(adapter, symbols=["BTC-USDT"], intervals=["1m"], duration_s=0.2)

    assert poll_count["n"] >= 2, (
        f"expected at least 2 polls under poll_interval_s=0.03 over 0.2s, got {poll_count['n']}"
    )
    assert len(yielded) == 1, f"expected dedup, got {len(yielded)} candles for the same close_time"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_new_close_time_is_emitted_after_dedup() -> None:
    """When a fresh closed candle appears in a later poll, it IS yielded."""
    now = datetime.now(tz=UTC)
    older = _kline_row(
        open_time=now - timedelta(minutes=3),
        close_time=now - timedelta(minutes=2),
        c="70000.00",
    )
    newer = _kline_row(
        open_time=now - timedelta(minutes=2),
        close_time=now - timedelta(minutes=1),
        c="71000.00",
    )

    state = {"phase": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        # First two polls: only ``older``. Subsequent polls: both rows.
        # The adapter yields ``older`` once on the first poll and
        # ``newer`` once on the later poll — never re-emits ``older``.
        if state["phase"] < 2:
            state["phase"] += 1
            return httpx.Response(200, json=[older])
        return httpx.Response(200, json=[older, newer])

    adapter = BinanceKlinesAdapter(
        poll_interval_s=0.03,
        transport=_make_transport(handler),
    )
    await adapter.connect()
    yielded = await _drive(adapter, symbols=["BTC-USDT"], intervals=["1m"], duration_s=0.3)

    closes = sorted(str(c.close) for c in yielded)
    assert closes == ["70000.00", "71000.00"], f"expected one of each close, got {[str(c.close) for c in yielded]}"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_http_error_is_swallowed_and_health_degrades() -> None:
    """Transport errors must not crash the stream; health reflects them.

    Health must be queried WHILE connected — once disconnected, the
    adapter intentionally collapses health to ``status=down`` regardless
    of the recent error window (no live opinion to give).
    """
    yielded: list[CandleClosedPayload] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"code": -1, "msg": "internal"})

    adapter = BinanceKlinesAdapter(
        poll_interval_s=0.03,
        transport=_make_transport(handler),
    )
    await adapter.connect()

    async def _runner() -> None:
        async for candle in adapter.stream_candles(["BTC-USDT"], ["1m"]):
            yielded.append(candle)

    task = asyncio.create_task(_runner())
    await asyncio.sleep(0.15)
    health = await adapter.get_health()  # query while still connected
    await adapter.disconnect()
    try:
        await asyncio.wait_for(task, timeout=1.0)
    except TimeoutError:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, RuntimeError, GeneratorExit):
            pass

    assert yielded == [], "no candles should have been yielded under 500s"
    assert health["exchange"] == "binance"
    assert health["status"] in {"degraded", "down"}, health
    assert health["error_rate_1m"] >= 0.5


@pytest.mark.asyncio
@pytest.mark.unit
async def test_health_is_healthy_after_successful_polls() -> None:
    now = datetime.now(tz=UTC)
    row = _kline_row(
        open_time=now - timedelta(minutes=2),
        close_time=now - timedelta(minutes=1),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[row])

    adapter = BinanceKlinesAdapter(
        poll_interval_s=0.03,
        transport=_make_transport(handler),
    )
    await adapter.connect()
    await _drive(adapter, symbols=["BTC-USDT"], intervals=["1m"], duration_s=0.15)
    health = await adapter.get_health()

    # Health is queried after disconnect — semantics: report cumulative
    # error rate over the recent window plus connection state. Even
    # post-disconnect, the recent window should reflect the successful
    # polls. Connection state takes precedence: post-disconnect, we
    # explicitly report "down".
    assert health["status"] == "down"
    # Re-check while still connected.
    adapter2 = BinanceKlinesAdapter(
        poll_interval_s=0.03,
        transport=_make_transport(handler),
    )
    await adapter2.connect()
    yielded: list[CandleClosedPayload] = []

    async def _runner() -> None:
        async for c in adapter2.stream_candles(["BTC-USDT"], ["1m"]):
            yielded.append(c)

    task = asyncio.create_task(_runner())
    await asyncio.sleep(0.1)
    health2 = await adapter2.get_health()
    await adapter2.disconnect()
    try:
        await asyncio.wait_for(task, timeout=1.0)
    except TimeoutError:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, RuntimeError, GeneratorExit):
            pass

    assert health2["status"] == "healthy", health2
    assert health2["error_rate_1m"] == 0.0


@pytest.mark.asyncio
@pytest.mark.unit
async def test_disconnected_adapter_reports_down() -> None:
    adapter = BinanceKlinesAdapter()
    health = await adapter.get_health()
    assert health["status"] == "down"
    assert health["error_rate_1m"] == 0.0


@pytest.mark.unit
def test_use_testnet_picks_testnet_base_url() -> None:
    a = BinanceKlinesAdapter(use_testnet=True)
    assert a._base_url == BINANCE_FAPI_TESTNET
    b = BinanceKlinesAdapter(use_testnet=False)
    assert b._base_url == BINANCE_FAPI_MAINNET


@pytest.mark.unit
def test_explicit_base_url_overrides_use_testnet() -> None:
    a = BinanceKlinesAdapter(
        base_url="http://localhost:9999",
        use_testnet=True,
    )
    assert a._base_url == "http://localhost:9999"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_stream_candles_before_connect_raises() -> None:
    adapter = BinanceKlinesAdapter()
    with pytest.raises(RuntimeError):
        async for _ in adapter.stream_candles(["BTC-USDT"], ["1m"]):
            pytest.fail("no candle should have been yielded")
