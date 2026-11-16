"""Unit tests for Binance symbol validation (exchangeInfo)."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from market_data_svc.backfill.exchange_info import (
    ExchangeInfoClient,
    parse_symbol_info,
    validate,
)

_PERP_INFO = {
    "symbols": [
        {"symbol": "BTCUSDT", "status": "TRADING", "onboardDate": 1569398400000, "contractType": "PERPETUAL"},
        {"symbol": "OLDCOINUSDT", "status": "SETTLING", "onboardDate": 1500000000000},
    ]
}
_SPOT_INFO = {"symbols": [{"symbol": "BTCUSDT", "status": "TRADING"}]}


def test_parse_perp_symbol_extracts_onboard_date() -> None:
    info = parse_symbol_info(_PERP_INFO, market_type="perp", symbol="BTC-USDT")
    assert info is not None
    assert info.binance_symbol == "BTCUSDT"
    assert info.is_tradable is True
    assert info.onboard_time == datetime.fromtimestamp(1569398400, tz=UTC)


def test_parse_spot_symbol_has_no_onboard_date() -> None:
    info = parse_symbol_info(_SPOT_INFO, market_type="spot", symbol="BTC-USDT")
    assert info is not None
    assert info.onboard_time is None


def test_parse_missing_symbol_returns_none() -> None:
    assert parse_symbol_info(_PERP_INFO, market_type="perp", symbol="NOPE-USDT") is None


def test_validate_accepts_trading_symbol() -> None:
    result = validate(_PERP_INFO, market_type="perp", symbol="BTC-USDT")
    assert result.valid is True
    assert result.reason is None


def test_validate_rejects_delisted_symbol() -> None:
    result = validate(_PERP_INFO, market_type="perp", symbol="OLDCOIN-USDT")
    assert result.valid is False
    assert "not tradable" in (result.reason or "")


def test_validate_rejects_unknown_symbol() -> None:
    result = validate(_PERP_INFO, market_type="perp", symbol="NOPE-USDT")
    assert result.valid is False
    assert "not listed" in (result.reason or "")


@pytest.mark.asyncio
async def test_client_caches_within_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    async def fake_fetch(self, endpoint, market_type):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        return _PERP_INFO

    monkeypatch.setattr(ExchangeInfoClient, "_fetch", fake_fetch)
    client = ExchangeInfoClient(ttl_seconds=100.0)

    r1 = await client.validate_symbol(market_type="perp", symbol="BTC-USDT", monotonic=0.0)
    r2 = await client.validate_symbol(market_type="perp", symbol="BTC-USDT", monotonic=50.0)
    assert r1.valid and r2.valid
    assert calls["n"] == 1  # second call served from cache


@pytest.mark.asyncio
async def test_client_refetches_after_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    async def fake_fetch(self, endpoint, market_type):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        return _PERP_INFO

    monkeypatch.setattr(ExchangeInfoClient, "_fetch", fake_fetch)
    client = ExchangeInfoClient(ttl_seconds=100.0)

    await client.validate_symbol(market_type="perp", symbol="BTC-USDT", monotonic=0.0)
    await client.validate_symbol(market_type="perp", symbol="BTC-USDT", monotonic=200.0)
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_client_real_fetch_via_mock_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "exchangeInfo" in str(request.url)
        return httpx.Response(200, json=_SPOT_INFO)

    async def patched_fetch(self, endpoint, market_type):  # type: ignore[no-untyped-def]
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(base_url=endpoint.base_url, transport=transport) as c:
            resp = await c.get("/api/v3/exchangeInfo")
            return resp.json()

    monkeypatch.setattr(ExchangeInfoClient, "_fetch", patched_fetch)
    client = ExchangeInfoClient()
    result = await client.validate_symbol(market_type="spot", symbol="BTC-USDT", monotonic=0.0)
    assert result.valid is True
