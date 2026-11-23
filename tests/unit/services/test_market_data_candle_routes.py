"""API contract tests for the market-data-svc candle chart endpoints.

DB access is stubbed at the route module boundary (``get_session``); the
SQL itself is covered by tests/integration/test_candle_query_db.py.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from market_data_svc import candle_routes
from market_data_svc.main import create_app

pytestmark = pytest.mark.unit

T0 = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)


def _row(open_time: datetime) -> tuple[Any, ...]:
    return (
        open_time,
        Decimal("100.5"),
        Decimal("101.5"),
        Decimal("99.5"),
        Decimal("100.75"),
        Decimal("10.5"),
        Decimal("1050.25"),
        42,
    )


class _StubResult:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[Any, ...]]:
        return self._rows


class _StubSession:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows
        self.calls = 0

    async def execute(self, statement: Any, params: Any = None) -> _StubResult:
        self.calls += 1
        return _StubResult(self.rows)


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(autouse=True)
def _clear_meta_cache() -> None:
    candle_routes.meta_cache.clear()


def _install_session(monkeypatch: pytest.MonkeyPatch, session: _StubSession) -> None:
    @asynccontextmanager
    async def _stub_get_session() -> AsyncIterator[_StubSession]:
        yield session

    monkeypatch.setattr(candle_routes, "get_session", _stub_get_session)


def test_get_candles_envelope(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_row(T0 - timedelta(minutes=5) * i) for i in range(3)]
    _install_session(monkeypatch, _StubSession(rows))

    resp = client.get(
        "/api/v1/candles",
        params={"symbol": "BTC-USDT", "exchange": "binance", "interval": "5m", "limit": 3},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "BTC-USDT"
    assert body["exchange"] == "binance"
    assert body["interval"] == "5m"
    assert body["source"] == "native"
    assert body["source_interval"] is None
    assert body["count"] == 3
    assert body["has_more"] is True  # page full
    assert body["next_before"] is not None
    candles = body["candles"]
    assert len(candles) == 3
    # Compact keys, epoch-second times, ascending order
    assert set(candles[0]) == {"t", "o", "h", "l", "c", "v", "qv", "n"}
    times = [c["t"] for c in candles]
    assert times == sorted(times)
    assert candles[-1]["t"] == int(T0.timestamp())
    assert candles[0]["o"] == 100.5
    assert candles[0]["n"] == 42


def test_get_candles_requires_symbol(client: TestClient) -> None:
    resp = client.get("/api/v1/candles")
    assert resp.status_code == 422


def test_get_candles_rejects_unknown_interval(client: TestClient) -> None:
    resp = client.get("/api/v1/candles", params={"symbol": "BTC-USDT", "interval": "3m"})
    assert resp.status_code == 422
    assert "interval" in resp.json()["detail"]


def test_get_candles_rejects_oversized_limit(client: TestClient) -> None:
    resp = client.get("/api/v1/candles", params={"symbol": "BTC-USDT", "limit": 99999})
    assert resp.status_code == 422


def test_get_candles_rejects_inverted_range(client: TestClient) -> None:
    resp = client.get(
        "/api/v1/candles",
        params={
            "symbol": "BTC-USDT",
            "from": "2026-02-01T00:00:00Z",
            "to": "2026-01-01T00:00:00Z",
        },
    )
    assert resp.status_code == 422


def test_get_candles_accepts_naive_datetimes_as_utc(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_session(monkeypatch, _StubSession([]))
    resp = client.get(
        "/api/v1/candles",
        params={
            "symbol": "BTC-USDT",
            "from": "2026-01-01T00:00:00",
            "to": "2026-02-01T00:00:00",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["from"] == "2026-01-01T00:00:00+00:00"
    assert body["candles"] == []
    assert body["has_more"] is False


def test_get_candles_returns_503_when_db_unavailable(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def _broken_get_session() -> AsyncIterator[_StubSession]:
        raise RuntimeError("Database not initialized")
        yield  # pragma: no cover

    monkeypatch.setattr(candle_routes, "get_session", _broken_get_session)
    resp = client.get("/api/v1/candles", params={"symbol": "BTC-USDT"})
    assert resp.status_code == 503


def test_meta_endpoint_shape_and_ttl_cache(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _StubSession([("binance", "BTC-USDT", "5m", T0 - timedelta(days=30), T0, 8640)])
    _install_session(monkeypatch, session)

    first = client.get("/api/v1/candles/meta")
    assert first.status_code == 200
    body = first.json()
    assert body["cached"] is False
    assert {"interval": "5m", "source": "native", "source_interval": None} in body["supported_intervals"]
    series = body["series"]
    expected = {
        "exchange": "binance",
        "symbol": "BTC-USDT",
        "interval": "5m",
        "first_open_time": (T0 - timedelta(days=30)).isoformat(),
        "last_open_time": T0.isoformat(),
        "candle_count": 8640,
    }
    assert len(series) == 1
    # The route also reports staleness against the wall clock; only the
    # stored-coverage fields are deterministic here.
    assert {k: series[0][k] for k in expected} == expected
    assert {"staleness_seconds", "stale"} <= series[0].keys()

    second = client.get("/api/v1/candles/meta")
    assert second.status_code == 200
    assert second.json()["cached"] is True
    assert session.calls == 1  # served from cache, no second DB hit
