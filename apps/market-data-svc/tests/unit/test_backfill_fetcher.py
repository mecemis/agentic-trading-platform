"""Unit tests for the backfill Binance→candles fetch/store core.

Pins the contract the backfill worker depends on:

* Perp vs spot endpoint + exchange-label resolution.
* Kline row → INSERT params (Decimal precision, ms→UTC), matching the live path.
* The open-candle-drop rule (never persist the still-open candle).
* Idempotent store: ``inserted`` comes from the ON-CONFLICT rowcount.
* Cursor advance past the last kline (no boundary double-fetch).
* HTTP fetch shape via httpx.MockTransport (no network).
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from market_data_svc.backfill.fetcher import (
    ChunkOutcome,
    endpoint_for,
    fetch_chunk,
    next_cursor_ms,
    parse_kline,
    store_chunk,
    to_binance_symbol,
)


def _kline(open_ms: int, close_ms: int, *, close: str = "100.5") -> list[Any]:
    # [open_time, open, high, low, close, volume, close_time, quote_vol, trades, ...]
    return [open_ms, "100.0", "101.0", "99.0", close, "12.5", close_ms, "1250.0", 42]


# --- endpoint resolution -----------------------------------------------------


def test_endpoint_perp_uses_fapi_and_binance_label() -> None:
    ep = endpoint_for("perp")
    assert ep.base_url == "https://fapi.binance.com"
    assert ep.klines_path == "/fapi/v1/klines"
    assert ep.exchange == "binance"


def test_endpoint_spot_uses_api_and_binance_spot_label() -> None:
    ep = endpoint_for("spot")
    assert ep.base_url == "https://api.binance.com"
    assert ep.exchange == "binance_spot"


def test_endpoint_unknown_raises() -> None:
    with pytest.raises(ValueError, match="unknown market_type"):
        endpoint_for("options")


def test_to_binance_symbol_strips_dash() -> None:
    assert to_binance_symbol("BTC-USDT") == "BTCUSDT"


# --- kline parsing -----------------------------------------------------------


def test_parse_kline_preserves_decimal_precision() -> None:
    raw = _kline(1_700_000_000_000, 1_700_000_059_999, close="42123.87654321")
    params = parse_kline(raw, symbol="BTC-USDT", interval="1m", exchange="binance")
    assert params["close"] == Decimal("42123.87654321")
    assert isinstance(params["open"], Decimal)
    assert params["trade_count"] == 42
    assert params["exchange"] == "binance"
    assert params["open_time"] == datetime.fromtimestamp(1_700_000_000, tz=UTC)


# --- store_chunk: drop-open + idempotent insert ------------------------------


def _mock_session(existing: int) -> tuple[MagicMock, MagicMock]:
    """Mock session whose count-existing query returns ``existing`` rows.

    store_chunk executes twice per chunk: the existing-count query (``.scalar()``)
    then the insert. inserted = attempted - existing.
    """
    result = MagicMock()
    result.scalar.return_value = existing
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()
    return session, result


@pytest.mark.asyncio
async def test_store_chunk_drops_open_candle() -> None:
    now_ms = 1_700_000_120_000
    rows = [
        _kline(1_700_000_000_000, 1_700_000_059_999),  # closed
        _kline(1_700_000_060_000, 1_700_000_119_999),  # closed
        _kline(1_700_000_120_000, 1_700_000_179_999),  # OPEN (close_time > now)
    ]
    session, _ = _mock_session(existing=0)  # none already present
    outcome = await store_chunk(session, rows, symbol="BTC-USDT", interval="1m", exchange="binance", now_ms=now_ms)
    assert outcome.dropped_open == 1
    assert outcome.candles_written_attempt == 2
    assert outcome.inserted == 2  # 2 attempted - 0 existing
    assert outcome.last_open_time_ms == 1_700_000_120_000  # cursor uses the raw last row
    # Only the 2 closed candles were sent to INSERT (last execute call = the insert).
    (_sql, payloads), _ = session.execute.call_args
    assert len(payloads) == 2


@pytest.mark.asyncio
async def test_store_chunk_dedupes_already_present() -> None:
    rows = [_kline(1_700_000_000_000, 1_700_000_059_999)]
    session, _ = _mock_session(existing=1)  # the candle already exists → ON CONFLICT DO NOTHING
    outcome = await store_chunk(
        session, rows, symbol="BTC-USDT", interval="1m", exchange="binance", now_ms=1_800_000_000_000
    )
    assert outcome.inserted == 0  # 1 attempted - 1 existing
    assert outcome.candles_written_attempt == 1


@pytest.mark.asyncio
async def test_store_chunk_empty_rows_no_execute() -> None:
    session, _ = _mock_session(existing=0)
    outcome = await store_chunk(
        session, [], symbol="BTC-USDT", interval="1m", exchange="binance", now_ms=1_800_000_000_000
    )
    assert outcome == ChunkOutcome(0, 0, 0, 0, None)
    session.execute.assert_not_called()


@pytest.mark.asyncio
async def test_store_chunk_all_open_no_execute() -> None:
    now_ms = 1_700_000_000_000
    rows = [_kline(1_700_000_000_000, 1_700_000_059_999)]  # close_time > now
    session, _ = _mock_session(existing=0)
    outcome = await store_chunk(session, rows, symbol="BTC-USDT", interval="1m", exchange="binance", now_ms=now_ms)
    assert outcome.dropped_open == 1
    assert outcome.inserted == 0
    session.execute.assert_not_called()


# --- cursor advance ----------------------------------------------------------


def test_next_cursor_advances_past_last_kline() -> None:
    # 1m interval = 60_000 ms; cursor must move past the last open by one bar.
    assert next_cursor_ms(1_700_000_000_000, 1_700_000_000_000, "1m") == 1_700_000_060_000


def test_next_cursor_never_regresses_before_chunk_end() -> None:
    assert next_cursor_ms(1_000, 5_000_000, "1m") == 5_000_000


# --- HTTP fetch shape --------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_chunk_issues_klines_request() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(200, json=[_kline(1_700_000_000_000, 1_700_000_059_999)])

    ep = endpoint_for("perp")
    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(base_url=ep.base_url, transport=transport) as client:
        rows = await fetch_chunk(
            client, ep, symbol="BTC-USDT", interval="1m", start_ms=1_700_000_000_000, end_ms=1_700_000_600_000
        )
    assert len(rows) == 1
    assert "symbol=BTCUSDT" in captured["url"]
    assert "interval=1m" in captured["url"]


@pytest.mark.asyncio
async def test_fetch_chunk_raises_on_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="rate limited")

    ep = endpoint_for("perp")
    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(base_url=ep.base_url, transport=transport) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await fetch_chunk(client, ep, symbol="BTC-USDT", interval="1m", start_ms=0, end_ms=1_000)
