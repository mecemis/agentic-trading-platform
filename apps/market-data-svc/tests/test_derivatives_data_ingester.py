"""Unit tests for DerivativesDataIngester (OI + taker-flow/CVD ingestion).

Pins the contract the derivatives-positioning data layer depends on:
* OI snapshots and taker klines map cleanly into UPSERT params (Decimal
  precision, ms→UTC timestamps, correct kline column indices 9/10).
* The still-open kline (close_time > now) is dropped — only finalized bars
  are persisted.
* Per-feed HTTP errors are swallowed (return 0), never crash the loop.

HTTP is intercepted via ``httpx.MockTransport``; the DB layer is mocked
(execute/commit contract only).
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from market_data_svc.derivatives_data_ingester import (
    DerivativesDataIngester,
    _parse_oi_snapshot,
    _parse_taker_kline,
    _to_binance_symbol,
    merge_metric_rows,
)

_FUTURE_MS = 4102444800000  # 2100-01-01 — reliably > now
_PAST_MS = 1717200000000  # 2024-06-01


@pytest.mark.unit
def test_to_binance_symbol() -> None:
    assert _to_binance_symbol("BTC-USDT") == "BTCUSDT"
    assert _to_binance_symbol("XRP-USDT") == "XRPUSDT"


@pytest.mark.unit
def test_parse_oi_snapshot() -> None:
    raw = {
        "symbol": "BTCUSDT",
        "sumOpenInterest": "97055.123",
        "sumOpenInterestValue": "6010000000.5",
        "timestamp": _PAST_MS,
    }
    out = _parse_oi_snapshot(raw, symbol="BTC-USDT", exchange="binance")
    assert out["symbol"] == "BTC-USDT"
    assert out["ts_ms"] == _PAST_MS
    assert out["oi_base"] == Decimal("97055.123")
    assert out["oi_usd"] == Decimal("6010000000.5")


@pytest.mark.unit
def test_parse_taker_kline_uses_indices_9_10() -> None:
    # [open_time,o,h,l,c,vol,close_time,qvol,count,taker_buy_vol(9),taker_buy_quote(10),ignore]
    row = [_PAST_MS, "1", "2", "0", "1", "3025.4", _PAST_MS + 3599999, "2e8", 49741, "1569.0", "1.06e8", "0"]
    out = _parse_taker_kline(row, symbol="BTC-USDT", exchange="binance", interval="1h")
    assert out["open_ms"] == _PAST_MS
    assert out["taker_buy_base"] == Decimal("1569.0")
    assert out["taker_buy_quote"] == Decimal("1.06e8")
    assert out["interval"] == "1h"


def _mock_db():
    session = AsyncMock()
    session.commit = AsyncMock()
    exec_result = MagicMock()
    exec_result.first = MagicMock(return_value=(1,))  # treated as inserted
    session.execute = AsyncMock(return_value=exec_result)
    gs = MagicMock()
    gs.return_value.__aenter__ = AsyncMock(return_value=session)
    gs.return_value.__aexit__ = AsyncMock(return_value=None)
    return gs, session


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://fapi.binance.com")


@pytest.mark.unit
async def test_ingest_metrics_merges_feeds_into_one_upsert() -> None:
    """OI and the four ratio feeds collapse into one row per timestamp, one execute."""
    gs, session = _mock_db()
    ing = DerivativesDataIngester(symbols=["BTC-USDT"], poll_interval_s=999.0)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/futures/data/openInterestHist":
            return httpx.Response(
                200,
                json=[
                    {
                        "symbol": "BTCUSDT",
                        "sumOpenInterest": "100",
                        "sumOpenInterestValue": "6e9",
                        "CMCCirculatingSupply": "20000000",
                        "timestamp": _PAST_MS,
                    },
                    {
                        "symbol": "BTCUSDT",
                        "sumOpenInterest": "101",
                        "sumOpenInterestValue": "6.1e9",
                        "CMCCirculatingSupply": "20000000",
                        "timestamp": _PAST_MS + 300000,
                    },
                ],
            )
        if path == "/futures/data/topLongShortPositionRatio":
            return httpx.Response(200, json=[{"longShortRatio": "1.5613", "timestamp": _PAST_MS}])
        if path.startswith("/futures/data/"):
            return httpx.Response(200, json=[{"longShortRatio": "1.1", "buySellRatio": "0.91", "timestamp": _PAST_MS}])
        raise AssertionError(f"unexpected path {path}")

    with patch("market_data_svc.derivatives_data_ingester.get_session", gs):
        async with _client(handler) as c:
            n = await ing._ingest_metrics(c, symbol="BTC-USDT")

    assert n == 2  # two distinct 5-min timestamps
    assert session.execute.await_count == 1  # ONE executemany, not one per row
    rows = session.execute.await_args.args[1]
    first = next(r for r in rows if r["ts_ms"] == _PAST_MS)
    assert first["oi_base"] == Decimal("100")
    assert first["circulating_supply"] == Decimal("20000000")
    assert first["toptrader_ls_position"] == Decimal("1.5613")
    assert first["taker_ls_vol_ratio"] == Decimal("0.91")
    # The later bucket only had OI; ratio columns stay None for COALESCE to skip.
    second = next(r for r in rows if r["ts_ms"] == _PAST_MS + 300000)
    assert second["oi_base"] == Decimal("101")
    assert second["toptrader_ls_position"] is None


@pytest.mark.unit
async def test_positioning_can_be_disabled() -> None:
    """With positioning off, only the OI endpoint is called."""
    gs, _session = _mock_db()
    ing = DerivativesDataIngester(symbols=["BTC-USDT"], poll_interval_s=999.0, positioning_enabled=False)
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(
            200,
            json=[{"symbol": "BTCUSDT", "sumOpenInterest": "1", "sumOpenInterestValue": "1", "timestamp": _PAST_MS}],
        )

    with patch("market_data_svc.derivatives_data_ingester.get_session", gs):
        async with _client(handler) as c:
            await ing._ingest_metrics(c, symbol="BTC-USDT")
    assert seen == ["/futures/data/openInterestHist"]


@pytest.mark.unit
async def test_ingest_taker_drops_still_open_candle() -> None:
    gs, session = _mock_db()
    ing = DerivativesDataIngester(symbols=["BTC-USDT"], poll_interval_s=999.0)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/fapi/v1/klines"
        return httpx.Response(
            200,
            json=[
                # closed bar (close_time in the past)
                [_PAST_MS, "1", "2", "0", "1", "10", _PAST_MS + 3599999, "x", 1, "4", "5", "0"],
                # still-open bar (close_time in the future) -> must be dropped
                [_FUTURE_MS, "1", "2", "0", "1", "10", _FUTURE_MS + 3599999, "x", 1, "4", "5", "0"],
            ],
        )

    with patch("market_data_svc.derivatives_data_ingester.get_session", gs):
        async with _client(handler) as c:
            n = await ing._ingest_taker(c, symbol="BTC-USDT")
    assert n == 1  # only the closed bar persisted
    assert session.execute.await_count == 1


@pytest.mark.unit
async def test_ingest_metrics_http_error_returns_zero() -> None:
    gs, session = _mock_db()
    ing = DerivativesDataIngester(symbols=["BTC-USDT"], poll_interval_s=999.0)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"msg": "rate limited"})

    with patch("market_data_svc.derivatives_data_ingester.get_session", gs):
        async with _client(handler) as c:
            n = await ing._ingest_metrics(c, symbol="BTC-USDT")
    assert n == 0
    session.execute.assert_not_awaited()


# --- merge semantics (pure) -------------------------------------------------


@pytest.mark.unit
def test_merge_outer_joins_timestamps_across_feeds() -> None:
    """A ratio bucket with no OI still produces a row, and vice versa.

    Feeds disagree about coverage (a fresh listing has OI before it has a
    top-trader ratio). Inner-joining would silently drop those buckets and
    leave permanent holes in the positioning series.
    """
    rows = merge_metric_rows(
        {
            "oi": [
                {"sumOpenInterest": "10", "sumOpenInterestValue": "100", "timestamp": 1000},
            ],
            "global_ls_account": [{"longShortRatio": "1.2", "timestamp": 2000}],
        },
        symbol="BTC-USDT",
        exchange="binance",
    )
    assert [r["ts_ms"] for r in rows] == [1000, 2000]  # sorted, both present
    assert rows[0]["oi_base"] == Decimal("10")
    assert rows[0]["global_ls_account"] is None
    assert rows[1]["oi_base"] is None
    assert rows[1]["global_ls_account"] == Decimal("1.2")


@pytest.mark.unit
def test_merge_skips_garbage_without_losing_the_batch() -> None:
    rows = merge_metric_rows(
        {
            "oi": [
                {"sumOpenInterest": "bad", "sumOpenInterestValue": "1", "timestamp": 1000},
                {"sumOpenInterest": "10", "sumOpenInterestValue": "100", "timestamp": 2000},
            ],
            "global_ls_account": [
                {"longShortRatio": "nope", "timestamp": 2000},
                {"timestamp": "not-a-ts"},
            ],
        },
        symbol="BTC-USDT",
        exchange="binance",
    )
    assert [r["ts_ms"] for r in rows] == [2000]
    assert rows[0]["oi_base"] == Decimal("10")
    assert rows[0]["global_ls_account"] is None


@pytest.mark.unit
def test_merge_returns_empty_for_empty_feeds() -> None:
    assert merge_metric_rows({}, symbol="BTC-USDT", exchange="binance") == []


# --- two-tier universe scheduling -------------------------------------------


@pytest.mark.unit
def test_extended_tier_polls_on_its_slower_multiple() -> None:
    """Core every cycle; the wide universe only every Nth, to respect the
    1000-req/5min futures-data budget."""
    ing = DerivativesDataIngester(
        symbols=["BTC-USDT", "ETH-USDT"],
        poll_interval_s=999.0,
        extended_every_n_cycles=3,
    )
    ing._extended_symbols = ["SOL-USDT", "DOGE-USDT"]

    assert ing._symbols_for_cycle() == ["BTC-USDT", "ETH-USDT", "SOL-USDT", "DOGE-USDT"]  # cycle 0
    ing._cycle = 1
    assert ing._symbols_for_cycle() == ["BTC-USDT", "ETH-USDT"]
    ing._cycle = 2
    assert ing._symbols_for_cycle() == ["BTC-USDT", "ETH-USDT"]
    ing._cycle = 3
    assert len(ing._symbols_for_cycle()) == 4


@pytest.mark.unit
def test_tracked_symbols_dedupes_core_out_of_extended() -> None:
    ing = DerivativesDataIngester(symbols=["BTC-USDT"], poll_interval_s=999.0)
    ing._extended_symbols = ["BTC-USDT", "SOL-USDT"]
    assert ing.tracked_symbols == ["BTC-USDT", "SOL-USDT"]


@pytest.mark.unit
def test_universe_refresh_is_skipped_when_disabled() -> None:
    ing = DerivativesDataIngester(symbols=["BTC-USDT"], poll_interval_s=999.0, universe_enabled=False)
    assert ing._due_for_universe_refresh(0.0) is False


@pytest.mark.unit
def test_universe_refresh_respects_its_interval() -> None:
    ing = DerivativesDataIngester(
        symbols=["BTC-USDT"],
        poll_interval_s=999.0,
        universe_enabled=True,
        universe_refresh_interval_s=100.0,
    )
    assert ing._due_for_universe_refresh(0.0) is True  # never refreshed yet
    ing._last_universe_refresh = 0.0
    assert ing._due_for_universe_refresh(50.0) is False
    assert ing._due_for_universe_refresh(150.0) is True


# --- candle persistence from the taker response -----------------------------


@pytest.mark.unit
async def test_taker_response_also_persists_the_candle() -> None:
    """The OHLCV half of the same response was being discarded, which left the
    wide scan universe with positioning data and no price history."""
    gs, session = _mock_db()
    ing = DerivativesDataIngester(symbols=["BTC-USDT"], poll_interval_s=999.0)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[[_PAST_MS, "10", "12", "9", "11", "100", _PAST_MS + 3599999, "1100", 7, "40", "440", "0"]],
        )

    with patch("market_data_svc.derivatives_data_ingester.get_session", gs):
        async with _client(handler) as c:
            await ing._ingest_taker(c, symbol="BTC-USDT")

    # Two statements: taker flow, then candles.
    assert session.execute.await_count == 2
    candles = session.execute.await_args_list[1].args[1]
    assert candles[0]["open"] == Decimal("10")
    assert candles[0]["high"] == Decimal("12")
    assert candles[0]["low"] == Decimal("9")
    assert candles[0]["close"] == Decimal("11")
    assert candles[0]["volume"] == Decimal("100")
    assert candles[0]["quote_volume"] == Decimal("1100")
    assert candles[0]["trade_count"] == 7
    assert candles[0]["interval"] == "1h"


@pytest.mark.unit
async def test_candle_persistence_can_be_disabled() -> None:
    gs, session = _mock_db()
    ing = DerivativesDataIngester(symbols=["BTC-USDT"], poll_interval_s=999.0, persist_candles=False)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[[_PAST_MS, "10", "12", "9", "11", "100", _PAST_MS + 3599999, "1100", 7, "40", "440", "0"]],
        )

    with patch("market_data_svc.derivatives_data_ingester.get_session", gs):
        async with _client(handler) as c:
            await ing._ingest_taker(c, symbol="BTC-USDT")
    assert session.execute.await_count == 1  # taker only


@pytest.mark.unit
async def test_still_open_candle_is_not_persisted_either() -> None:
    """The open-bar rule must apply to both writes, or the candle table gets a
    partial bar that later reads treat as final."""
    gs, session = _mock_db()
    ing = DerivativesDataIngester(symbols=["BTC-USDT"], poll_interval_s=999.0)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[[_FUTURE_MS, "1", "2", "0", "1", "10", _FUTURE_MS + 3599999, "x", 1, "4", "5", "0"]],
        )

    with patch("market_data_svc.derivatives_data_ingester.get_session", gs):
        async with _client(handler) as c:
            n = await ing._ingest_taker(c, symbol="BTC-USDT")
    assert n == 0
    session.execute.assert_not_awaited()
