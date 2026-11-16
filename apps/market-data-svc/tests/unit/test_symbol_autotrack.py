"""Unit tests for dynamic symbol auto-tracking (backfilled pairs go live)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from market_data_svc.candle_query import fetch_recent_symbols
from market_data_svc.service import MarketDataService


class _StubResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows


class _StubExecutor:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows
        self.last_params: dict[str, Any] | None = None

    async def execute(self, _statement: Any, params: Any = None, /) -> _StubResult:
        self.last_params = params
        return _StubResult(self._rows)


@pytest.mark.asyncio
async def test_fetch_recent_symbols_returns_symbols_and_bounds() -> None:
    ex = _StubExecutor([("BTC-USDT",), ("LDO-USDT",)])
    since = datetime(2026, 7, 1, tzinfo=UTC)
    out = await fetch_recent_symbols(ex, exchange="binance", interval="1m", since=since)

    assert out == ["BTC-USDT", "LDO-USDT"]
    assert ex.last_params == {"exchange": "binance", "interval": "1m", "since": since}


class _FakeAdapter:
    def __init__(self, exchange: str) -> None:
        self.exchange = exchange


class _FakeSessionCM:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_: object) -> bool:
        return False


def _make_service() -> MarketDataService:
    return MarketDataService(
        adapter=_FakeAdapter("binance"),  # type: ignore[arg-type]
        nats_bus=object(),  # type: ignore[arg-type]
        trading_env="paper",
        symbols=["BTC-USDT", "ETH-USDT"],
        intervals=["1m"],
        auto_track_enabled=True,
        auto_track_max_age_days=7,
    )


@pytest.mark.asyncio
async def test_refresh_adopts_recent_pair_and_mutates_list_in_place(monkeypatch: Any) -> None:
    svc = _make_service()
    monkeypatch.setattr("market_data_svc.service.get_session", lambda: _FakeSessionCM())

    async def _recent(*_a: Any, **_k: Any) -> list[str]:
        return ["LDO-USDT", "BTC-USDT"]  # LDO just backfilled; BTC already live

    monkeypatch.setattr("market_data_svc.service.fetch_recent_symbols", _recent)

    tracked_list = svc._symbols  # the object the adapter iterates
    await svc._refresh_symbols()

    # base ∪ recent, sorted, and the SAME list object (so the adapter sees it).
    assert svc._symbols == ["BTC-USDT", "ETH-USDT", "LDO-USDT"]
    assert svc._symbols is tracked_list


@pytest.mark.asyncio
async def test_refresh_keeps_base_when_nothing_recent(monkeypatch: Any) -> None:
    svc = _make_service()
    monkeypatch.setattr("market_data_svc.service.get_session", lambda: _FakeSessionCM())

    async def _none(*_a: Any, **_k: Any) -> list[str]:
        return []

    monkeypatch.setattr("market_data_svc.service.fetch_recent_symbols", _none)
    await svc._refresh_symbols()

    assert svc._symbols == ["BTC-USDT", "ETH-USDT"]


@pytest.mark.asyncio
async def test_refresh_query_failure_leaves_symbols_untouched(monkeypatch: Any) -> None:
    svc = _make_service()

    def _boom() -> _FakeSessionCM:
        raise RuntimeError("db down")

    monkeypatch.setattr("market_data_svc.service.get_session", _boom)
    await svc._refresh_symbols()  # must not raise

    assert svc._symbols == ["BTC-USDT", "ETH-USDT"]


def _make_equity_service(source: Any) -> MarketDataService:
    return MarketDataService(
        adapter=_FakeAdapter("alpaca"),  # type: ignore[arg-type]
        nats_bus=object(),  # type: ignore[arg-type]
        trading_env="paper",
        symbols=["AAPL", "MSFT"],
        intervals=["1h", "1d"],
        auto_track_enabled=True,
        symbol_source=source,
    )


@pytest.mark.asyncio
async def test_an_injected_source_replaces_the_fresh_candles_query() -> None:
    # Equities cannot use "what already has candles" to decide what to track:
    # a name the scanner just surfaced has no candles at all, which is exactly
    # why it needs adopting. The source answers from intent instead.
    async def _universe() -> list[str]:
        return ["AAPL", "MSFT", "IMVT"]

    svc = _make_equity_service(_universe)
    tracked_list = svc._symbols
    await svc._refresh_symbols()

    assert svc._symbols == ["AAPL", "MSFT", "IMVT"]
    assert svc._symbols is tracked_list  # same object the adapter iterates


@pytest.mark.asyncio
async def test_an_empty_source_answer_does_not_stop_ingestion() -> None:
    # "I could not tell you" must not read as "track nothing" — that would halt
    # equity ingestion silently on one bad query.
    async def _empty() -> list[str]:
        return []

    svc = _make_equity_service(_empty)
    await svc._refresh_symbols()

    assert svc._symbols == ["AAPL", "MSFT"]


@pytest.mark.asyncio
async def test_a_failing_source_leaves_the_live_set_alone() -> None:
    async def _boom() -> list[str]:
        raise RuntimeError("db down")

    svc = _make_equity_service(_boom)
    await svc._refresh_symbols()  # must not raise

    assert svc._symbols == ["AAPL", "MSFT"]
