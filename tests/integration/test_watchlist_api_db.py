"""End-to-end watchlist API tests: HTTP → routes → SQL → real TimescaleDB.

Exercises the real market-data-svc app (no lifespan — ingesters stay off)
with ``init_db`` pointed at the integration database: add captures the
entry price from seeded candles, list advances extremes from newer
candles, re-add is idempotent, delete removes.

Rows are seeded under a per-run unique symbol with exchange='itest' and a
per-run owner, and deleted afterwards.

Run locally::

    docker-compose up -d postgres
    uv run pytest -m integration tests/integration/test_watchlist_api_db.py
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from market_data_svc.config import MarketDataSettings
from market_data_svc.main import create_app
from market_data_svc.watchlist import routes as watchlist_routes
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from platform_config.database import close_db, get_session, init_db

pytestmark = pytest.mark.integration

_EXCHANGE = "itest"
_INTERVAL = "1m"

_INSERT_CANDLE_SQL = text(
    """
    INSERT INTO market_data.candles
        (exchange, symbol, interval, open_time, close_time,
         open, high, low, close, volume, quote_volume, trade_count)
    VALUES
        (:exchange, :symbol, :interval, :open_time, :close_time,
         :open, :high, :low, :close, 1, 1, 1)
    ON CONFLICT ON CONSTRAINT uq_candle DO NOTHING
    """
)


@pytest.fixture()
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            watchlist = await conn.scalar(text("SELECT to_regclass('market_data.watchlist_entries')"))
    except Exception as exc:  # pragma: no cover - infra not running
        await engine.dispose()
        pytest.skip(f"database unavailable: {exc}")
    if watchlist is None:
        await engine.dispose()
        pytest.skip("market_data.watchlist_entries missing — run migrations first (0038)")
    yield engine
    await engine.dispose()


@pytest.fixture()
def symbol() -> str:
    return f"WLAPI-{uuid.uuid4().hex[:8].upper()}"


@pytest.fixture()
def owner() -> str:
    return f"itest-{uuid.uuid4().hex[:8]}"


@pytest.fixture()
async def app_db(database_url: str, engine: AsyncEngine, symbol: str, owner: str) -> AsyncIterator[None]:
    init_db(database_url)
    yield
    async with get_session() as session:
        await session.execute(
            text("DELETE FROM market_data.candles WHERE exchange = :ex AND symbol = :sym"),
            {"ex": _EXCHANGE, "sym": symbol},
        )
        await session.execute(text("DELETE FROM market_data.watchlist_entries WHERE owner = :owner"), {"owner": owner})
    await close_db()


@pytest.fixture()
async def client(app_db: None) -> AsyncIterator[httpx.AsyncClient]:
    # ASGITransport keeps app requests in the test's event loop — the
    # asyncpg pool from init_db must never be shared across loops.
    app = create_app(MarketDataSettings())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    # Route settings are module-level; restore defaults for other tests.
    watchlist_routes.init_watchlist_routes(MarketDataSettings())


async def _seed_candles(
    symbol: str,
    bars: list[tuple[int, float, float, float, float]],  # (minutes_ago, open, high, low, close)
) -> None:
    now = datetime.now(tz=UTC).replace(second=0, microsecond=0)
    async with get_session() as session:
        for minutes_ago, open_p, high, low, close in bars:
            open_time = now - timedelta(minutes=minutes_ago)
            await session.execute(
                _INSERT_CANDLE_SQL,
                {
                    "exchange": _EXCHANGE,
                    "symbol": symbol,
                    "interval": _INTERVAL,
                    "open_time": open_time,
                    "close_time": open_time + timedelta(minutes=1),
                    "open": open_p,
                    "high": high,
                    "low": low,
                    "close": close,
                },
            )


@pytest.mark.asyncio
async def test_full_lifecycle_add_list_refresh_delete(client: httpx.AsyncClient, symbol: str, owner: str) -> None:
    # Freshest candle closes at 100_000 → entry price.
    await _seed_candles(symbol, [(3, 99_900, 100_100, 99_800, 99_950), (2, 99_950, 100_050, 99_900, 100_000)])

    resp = await client.post("/api/v1/watchlist", json={"symbol": symbol, "exchange": _EXCHANGE, "owner": owner})
    assert resp.status_code == 201, resp.text
    entry = resp.json()["entry"]
    assert entry["entry_price"] == 100_000.0
    assert entry["current_change_pct"] == pytest.approx(0.0)
    entry_id = entry["entry_id"]

    # Idempotent re-add.
    resp = await client.post("/api/v1/watchlist", json={"symbol": symbol, "exchange": _EXCHANGE, "owner": owner})
    assert resp.status_code == 200
    assert resp.json()["created"] is False
    assert resp.json()["entry"]["entry_id"] == entry_id

    # New candles: spike to 110k, dip to 92k, settle at 105k.
    await _seed_candles(symbol, [(1, 100_000, 110_000, 92_000, 105_000)])

    resp = await client.get("/api/v1/watchlist", params={"owner": owner})
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 1
    listed = body["entries"][0]
    assert listed["entry_price"] == 100_000.0  # immutable
    assert listed["last_price"] == 105_000.0
    assert listed["current_change_pct"] == pytest.approx(5.0)
    assert listed["highest_price_since_added"] == 110_000.0
    assert listed["max_gain_pct"] == pytest.approx(10.0)
    assert listed["lowest_price_since_added"] == 92_000.0
    assert listed["max_drawdown_pct"] == pytest.approx(-8.0)

    # Single-entry refresh with no new candles returns the same state.
    resp = await client.post(f"/api/v1/watchlist/{entry_id}/refresh")
    assert resp.status_code == 200
    assert resp.json()["entry"]["last_price"] == 105_000.0

    resp = await client.delete(f"/api/v1/watchlist/{entry_id}")
    assert resp.status_code == 204
    resp = await client.get("/api/v1/watchlist", params={"owner": owner})
    assert resp.json()["count"] == 0


@pytest.mark.asyncio
async def test_add_without_price_data_is_a_clean_404(client: httpx.AsyncClient, owner: str) -> None:
    resp = await client.post(
        "/api/v1/watchlist",
        json={"symbol": f"MISSING-{uuid.uuid4().hex[:6].upper()}", "exchange": _EXCHANGE, "owner": owner},
    )

    assert resp.status_code == 404
    assert "price data" in resp.json()["detail"]
