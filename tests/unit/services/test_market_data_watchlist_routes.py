"""API contract tests for the market-data-svc watchlist endpoints.

The repository layer is replaced with an in-memory fake (the SQL itself is
exercised against a real database in integration runs); ``get_session`` is
stubbed at the route module boundary like the candle route tests.
"""

from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from market_data_svc.config import MarketDataSettings
from market_data_svc.main import create_app
from market_data_svc.watchlist import routes
from market_data_svc.watchlist.logic import PriceWindow, TrackingState
from market_data_svc.watchlist.repository import LatestCandle, WatchlistRecord

pytestmark = pytest.mark.unit

T0 = datetime(2026, 7, 7, 12, 0, tzinfo=UTC)


class FakeRepo:
    """In-memory stand-in for the watchlist repository module."""

    def __init__(self) -> None:
        self.latest: dict[tuple[str, str], LatestCandle] = {}
        self.windows: dict[tuple[str, str], list[PriceWindow]] = {}
        self.entries: dict[str, WatchlistRecord] = {}
        self.update_calls = 0

    # --- candle reads -----------------------------------------------------
    async def fetch_latest_candle(
        self, session: Any, *, exchange: str, symbol: str, interval: str, not_before: datetime
    ) -> LatestCandle | None:
        candle = self.latest.get((exchange, symbol))
        if candle is None or candle.close_time < not_before:
            return None
        return candle

    async def fetch_price_window(
        self, session: Any, *, exchange: str, symbol: str, interval: str, after_open_time: datetime
    ) -> PriceWindow | None:
        queue = self.windows.get((exchange, symbol), [])
        return queue.pop(0) if queue else None

    # --- entry CRUD ---------------------------------------------------------
    async def get_entry_by_pair(
        self, session: Any, *, owner: str, exchange: str, symbol: str
    ) -> WatchlistRecord | None:
        for record in self.entries.values():
            if (record.owner, record.exchange, record.symbol) == (owner, exchange, symbol):
                return record
        return None

    async def count_entries(self, session: Any, *, owner: str) -> int:
        return sum(1 for r in self.entries.values() if r.owner == owner)

    async def insert_entry(
        self,
        session: Any,
        *,
        owner: str,
        symbol: str,
        exchange: str,
        added_at: datetime,
        entry_price_source: str,
        state: TrackingState,
        now: datetime,
        note: str | None = None,
    ) -> WatchlistRecord | None:
        if await self.get_entry_by_pair(session, owner=owner, exchange=exchange, symbol=symbol) is not None:
            return None
        record = WatchlistRecord(
            entry_id=str(uuid4()),
            owner=owner,
            symbol=symbol,
            exchange=exchange,
            added_at=added_at,
            entry_price=state.entry_price,
            entry_price_source=entry_price_source,
            state=state,
            created_at=now,
            updated_at=now,
        )
        self.entries[record.entry_id] = record
        return record

    async def get_entry(self, session: Any, *, entry_id: str) -> WatchlistRecord | None:
        return self.entries.get(entry_id)

    async def list_entries(self, session: Any, *, owner: str) -> list[WatchlistRecord]:
        return [r for r in self.entries.values() if r.owner == owner]

    async def update_tracking(self, session: Any, *, entry_id: str, state: TrackingState, now: datetime) -> None:
        self.update_calls += 1
        record = self.entries[entry_id]
        self.entries[entry_id] = dataclasses.replace(record, state=state, updated_at=now)

    async def delete_entry(self, session: Any, *, entry_id: str) -> bool:
        return self.entries.pop(entry_id, None) is not None


@pytest.fixture()
def repo(monkeypatch: pytest.MonkeyPatch) -> FakeRepo:
    fake = FakeRepo()
    for name in (
        "fetch_latest_candle",
        "fetch_price_window",
        "get_entry_by_pair",
        "count_entries",
        "insert_entry",
        "get_entry",
        "list_entries",
        "update_tracking",
        "delete_entry",
    ):
        monkeypatch.setattr(routes.repository, name, getattr(fake, name))

    @asynccontextmanager
    async def _stub_get_session() -> AsyncIterator[object]:
        yield object()

    monkeypatch.setattr(routes, "get_session", _stub_get_session)
    return fake


@pytest.fixture()
def client(repo: FakeRepo) -> TestClient:
    return TestClient(create_app())


def _fresh_candle(close: float) -> LatestCandle:
    now = datetime.now(tz=UTC)
    return LatestCandle(close=close, open_time=now - timedelta(minutes=1), close_time=now)


def _window(*, high: float, low: float, last_close: float) -> PriceWindow:
    now = datetime.now(tz=UTC)
    return PriceWindow(
        high=high, low=low, last_close=last_close, last_open_time=now, last_close_time=now + timedelta(minutes=1)
    )


def _add(client: TestClient, symbol: str = "BTC-USDT") -> dict[str, Any]:
    resp = client.post("/api/v1/watchlist", json={"symbol": symbol})
    assert resp.status_code == 201, resp.text
    return resp.json()["entry"]


class TestAdd:
    def test_add_records_entry_price_from_latest_candle(self, client: TestClient, repo: FakeRepo) -> None:
        repo.latest[("binance", "BTC-USDT")] = _fresh_candle(100_000.0)

        resp = client.post("/api/v1/watchlist", json={"symbol": "btc-usdt"})

        assert resp.status_code == 201
        body = resp.json()
        assert body["created"] is True
        entry = body["entry"]
        assert entry["symbol"] == "BTC-USDT"
        assert entry["exchange"] == "binance"
        assert entry["entry_price"] == 100_000.0
        assert entry["last_price"] == 100_000.0
        assert entry["highest_price_since_added"] == 100_000.0
        assert entry["lowest_price_since_added"] == 100_000.0
        assert entry["current_change_pct"] == pytest.approx(0.0)
        assert entry["entry_price_source"] == "candle_1m"

    def test_re_add_is_idempotent_and_keeps_entry_price(self, client: TestClient, repo: FakeRepo) -> None:
        repo.latest[("binance", "BTC-USDT")] = _fresh_candle(100_000.0)
        first = _add(client)

        # Price moved since; re-add must NOT re-capture the entry price.
        repo.latest[("binance", "BTC-USDT")] = _fresh_candle(120_000.0)
        resp = client.post("/api/v1/watchlist", json={"symbol": "BTC-USDT"})

        assert resp.status_code == 200
        body = resp.json()
        assert body["created"] is False
        assert body["entry"]["entry_id"] == first["entry_id"]
        assert body["entry"]["entry_price"] == 100_000.0
        assert len(repo.entries) == 1

    def test_add_rejects_malformed_symbol(self, client: TestClient, repo: FakeRepo) -> None:
        resp = client.post("/api/v1/watchlist", json={"symbol": "BTCUSDT"})

        assert resp.status_code == 422
        assert "symbol" in resp.json()["detail"]

    def test_add_unknown_pair_returns_404(self, client: TestClient, repo: FakeRepo) -> None:
        resp = client.post("/api/v1/watchlist", json={"symbol": "NOPE-USDT"})

        assert resp.status_code == 404
        assert "NOPE-USDT" in resp.json()["detail"]

    def test_add_stale_price_data_returns_404(self, client: TestClient, repo: FakeRepo) -> None:
        stale_time = datetime.now(tz=UTC) - timedelta(days=3)
        repo.latest[("binance", "OLD-USDT")] = LatestCandle(
            close=1.0, open_time=stale_time, close_time=stale_time + timedelta(minutes=1)
        )

        resp = client.post("/api/v1/watchlist", json={"symbol": "OLD-USDT"})

        assert resp.status_code == 404

    def test_add_beyond_cap_returns_409(self, client: TestClient, repo: FakeRepo) -> None:
        routes.init_watchlist_routes(MarketDataSettings(watchlist_max_entries=1))
        try:
            repo.latest[("binance", "BTC-USDT")] = _fresh_candle(100_000.0)
            repo.latest[("binance", "ETH-USDT")] = _fresh_candle(3_000.0)
            _add(client)

            resp = client.post("/api/v1/watchlist", json={"symbol": "ETH-USDT"})

            assert resp.status_code == 409
            assert "full" in resp.json()["detail"]
        finally:
            routes.init_watchlist_routes(MarketDataSettings())


class TestListAndRefresh:
    def test_price_rise_updates_change_gain_and_high(self, client: TestClient, repo: FakeRepo) -> None:
        repo.latest[("binance", "BTC-USDT")] = _fresh_candle(100_000.0)
        _add(client)
        repo.windows[("binance", "BTC-USDT")] = [_window(high=110_000.0, low=99_500.0, last_close=105_000.0)]

        resp = client.get("/api/v1/watchlist")

        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 1
        entry = body["entries"][0]
        assert entry["entry_price"] == 100_000.0  # immutable
        assert entry["last_price"] == 105_000.0
        assert entry["current_change_pct"] == pytest.approx(5.0)
        assert entry["highest_price_since_added"] == 110_000.0
        assert entry["max_gain_pct"] == pytest.approx(10.0)

    def test_price_drop_updates_change_drawdown_and_low(self, client: TestClient, repo: FakeRepo) -> None:
        repo.latest[("binance", "BTC-USDT")] = _fresh_candle(100_000.0)
        _add(client)
        repo.windows[("binance", "BTC-USDT")] = [_window(high=100_100.0, low=92_000.0, last_close=96_000.0)]

        resp = client.get("/api/v1/watchlist")

        entry = resp.json()["entries"][0]
        assert entry["entry_price"] == 100_000.0  # immutable
        assert entry["last_price"] == 96_000.0
        assert entry["current_change_pct"] == pytest.approx(-4.0)
        assert entry["lowest_price_since_added"] == 92_000.0
        assert entry["max_drawdown_pct"] == pytest.approx(-8.0)

    def test_refresh_persists_once_and_no_new_candles_skips_write(self, client: TestClient, repo: FakeRepo) -> None:
        repo.latest[("binance", "BTC-USDT")] = _fresh_candle(100_000.0)
        _add(client)
        repo.windows[("binance", "BTC-USDT")] = [_window(high=101_000.0, low=99_000.0, last_close=100_500.0)]

        first = client.get("/api/v1/watchlist").json()["entries"][0]
        assert repo.update_calls == 1

        # Queue is empty now → no new candles → identical payload, no write.
        second = client.get("/api/v1/watchlist").json()["entries"][0]
        assert repo.update_calls == 1
        assert second["last_price"] == first["last_price"]
        assert second["highest_price_since_added"] == first["highest_price_since_added"]

    def test_refresh_false_returns_stored_state(self, client: TestClient, repo: FakeRepo) -> None:
        repo.latest[("binance", "BTC-USDT")] = _fresh_candle(100_000.0)
        _add(client)
        repo.windows[("binance", "BTC-USDT")] = [_window(high=110_000.0, low=99_000.0, last_close=105_000.0)]

        resp = client.get("/api/v1/watchlist", params={"refresh": "false"})

        entry = resp.json()["entries"][0]
        assert entry["last_price"] == 100_000.0
        assert repo.update_calls == 0

    def test_single_entry_refresh_endpoint(self, client: TestClient, repo: FakeRepo) -> None:
        repo.latest[("binance", "BTC-USDT")] = _fresh_candle(100_000.0)
        entry = _add(client)
        repo.windows[("binance", "BTC-USDT")] = [_window(high=104_000.0, low=100_000.0, last_close=103_000.0)]

        resp = client.post(f"/api/v1/watchlist/{entry['entry_id']}/refresh")

        assert resp.status_code == 200
        refreshed = resp.json()["entry"]
        assert refreshed["last_price"] == 103_000.0
        assert refreshed["current_change_pct"] == pytest.approx(3.0)

    def test_refresh_unknown_entry_returns_404(self, client: TestClient, repo: FakeRepo) -> None:
        resp = client.post(f"/api/v1/watchlist/{uuid4()}/refresh")

        assert resp.status_code == 404


class TestDelete:
    def test_delete_then_gone(self, client: TestClient, repo: FakeRepo) -> None:
        repo.latest[("binance", "BTC-USDT")] = _fresh_candle(100_000.0)
        entry = _add(client)

        resp = client.delete(f"/api/v1/watchlist/{entry['entry_id']}")
        assert resp.status_code == 204
        assert repo.entries == {}

        resp = client.delete(f"/api/v1/watchlist/{entry['entry_id']}")
        assert resp.status_code == 404

    def test_delete_malformed_id_returns_422(self, client: TestClient, repo: FakeRepo) -> None:
        resp = client.delete("/api/v1/watchlist/not-a-uuid")

        assert resp.status_code == 422


class TestNoTradingSideEffects:
    """The watchlist is observation-only: no events, no NATS, no execution."""

    def test_watchlist_modules_never_touch_the_event_bus(self) -> None:
        import inspect

        from market_data_svc.watchlist import logic, repository
        from market_data_svc.watchlist import routes as watchlist_routes

        for module in (logic, repository, watchlist_routes):
            source = inspect.getsource(module)
            for forbidden in ("platform_events", "get_nats", "nats_client", "publish"):
                assert forbidden not in source, f"{module.__name__} references {forbidden!r}"
