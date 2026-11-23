"""API contract tests for the market-data-svc levels endpoint.

``fetch_candles`` is stubbed at the route module boundary (the SQL is
exercised against a real database in integration runs); ``get_session``
is stubbed the same way as the candle/watchlist route tests.
"""

from __future__ import annotations

import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from market_data_svc.candle_query import CandlePage, CandleQuery, CandleRow
from market_data_svc.levels import routes as levels_routes
from market_data_svc.main import create_app

pytestmark = pytest.mark.unit

T0 = datetime(2026, 7, 1, 0, 0, tzinfo=UTC)


def _wave_candles(count: int, *, step: timedelta) -> tuple[CandleRow, ...]:
    candles = []
    for i in range(count):
        mid = 100.0 + 5.0 * math.sin(2.0 * math.pi * i / 20.0)
        candles.append(
            CandleRow(
                open_time=T0 + step * i,
                open=mid,
                high=mid + 1.0,
                low=mid - 1.0,
                close=mid,
                volume=1.0,
                quote_volume=1.0,
                trade_count=1,
            )
        )
    return tuple(candles)


def _page(candles: tuple[CandleRow, ...]) -> CandlePage:
    return CandlePage(
        candles=candles,
        has_more=False,
        next_before=None,
        source="native",
        source_interval=None,
        fallback_used=False,
    )


@pytest.fixture()
def stubbed_candles(monkeypatch: pytest.MonkeyPatch) -> dict[str, tuple[CandleRow, ...]]:
    """Route stubs serving per-interval synthetic candles."""
    data: dict[str, tuple[CandleRow, ...]] = {
        "5m": _wave_candles(200, step=timedelta(minutes=5)),
        "1h": _wave_candles(200, step=timedelta(hours=1)),
    }

    async def _fake_fetch(session: Any, query: CandleQuery, *, now: datetime) -> CandlePage:
        return _page(data.get(query.interval, ()))

    @asynccontextmanager
    async def _stub_get_session() -> AsyncIterator[object]:
        yield object()

    monkeypatch.setattr(levels_routes, "fetch_candles", _fake_fetch)
    monkeypatch.setattr(levels_routes, "get_session", _stub_get_session)
    return data


@pytest.fixture()
def client(stubbed_candles: dict[str, tuple[CandleRow, ...]]) -> TestClient:
    return TestClient(create_app())


class TestGetLevels:
    def test_happy_path_serves_levels_zones_and_bias(self, client: TestClient) -> None:
        resp = client.get("/api/v1/levels", params={"symbol": "BTC-USDT", "interval": "5m"})

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["symbol"] == "BTC-USDT"
        assert body["exchange"] == "binance"
        assert body["interval"] == "5m"
        assert body["candle_count"] == 200
        assert body["atr"] > 0.0
        assert body["levels"], "wave data must produce levels"
        for level in body["levels"]:
            assert level["kind"] in ("support", "resistance")
            assert level["first_touch_t"] <= level["last_touch_t"]
        for zone in body["zones"]:
            assert zone["low"] < zone["level_price"] < zone["high"]
            assert zone["kind"] in ("accumulation", "distribution")
        assert body["bias"]["direction"] in ("up", "down", "neutral")
        # Pivot source (1h) spans >8 days, so daily pivots must be present.
        assert body["pivots"] is not None
        assert body["pivots"]["period"] == "day"

    def test_unsupported_interval_is_422(self, client: TestClient) -> None:
        resp = client.get("/api/v1/levels", params={"symbol": "BTC-USDT", "interval": "3m"})

        assert resp.status_code == 422
        assert "unsupported interval" in resp.json()["detail"]

    def test_insufficient_candles_is_422(
        self, client: TestClient, stubbed_candles: dict[str, tuple[CandleRow, ...]]
    ) -> None:
        stubbed_candles["5m"] = stubbed_candles["5m"][:10]

        resp = client.get("/api/v1/levels", params={"symbol": "BTC-USDT", "interval": "5m"})

        assert resp.status_code == 422
        assert "at least" in resp.json()["detail"]

    def test_database_unavailable_is_503(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        @asynccontextmanager
        async def _broken_session() -> AsyncIterator[object]:
            raise RuntimeError("no engine")
            yield object()  # pragma: no cover

        monkeypatch.setattr(levels_routes, "get_session", _broken_session)

        resp = client.get("/api/v1/levels", params={"symbol": "BTC-USDT", "interval": "5m"})

        assert resp.status_code == 503
