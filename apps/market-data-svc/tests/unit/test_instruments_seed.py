"""Unit tests for instrument-registry seeding (equities roadmap E1.4).

Pins the seeding contract without a database:

* the configured equity universe becomes ('alpaca', ticker) insert
  params — NATS-unsafe tickers (D6) are filtered out;
* every insert is ON CONFLICT DO NOTHING (idempotent, never overwrites
  operator edits) and only genuinely-new rows are counted;
* crypto adoption scans the recent candle window, excludes mock/testnet/
  alpaca feeds, and derives asset class + quote currency in SQL.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from market_data_svc.instruments_seed import (
    SeedCounts,
    equity_universe_rows,
    seed_instruments,
)


class FakeResult:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class FakeExecutor:
    """Records (sql, params) and replays scripted rowcounts."""

    def __init__(self, rowcounts: list[int]) -> None:
        self.calls: list[tuple[str, Any]] = []
        self._rowcounts = list(rowcounts)

    async def execute(self, statement: Any, params: Any = None, /) -> FakeResult:
        self.calls.append((str(statement), params))
        return FakeResult(self._rowcounts.pop(0) if self._rowcounts else 0)


@pytest.mark.unit
def test_equity_universe_rows_filters_nats_unsafe_tickers() -> None:
    rows = equity_universe_rows(["AAPL", "BRK.B", "MSFT", "btc-usdt"])
    assert rows == [
        {"exchange": "alpaca", "symbol": "AAPL"},
        {"exchange": "alpaca", "symbol": "MSFT"},
    ]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_seed_counts_only_new_rows() -> None:
    now = datetime(2026, 7, 13, 12, 0, tzinfo=UTC)
    # AAPL inserted (1), MSFT already present (0), crypto adopt inserts 5.
    executor = FakeExecutor(rowcounts=[1, 0, 5])

    counts = await seed_instruments(executor, equity_symbols=["AAPL", "MSFT"], now=now)

    assert counts == SeedCounts(equities_inserted=1, crypto_adopted=5)
    assert len(executor.calls) == 3

    equity_sql, equity_params = executor.calls[0]
    assert "INSERT INTO market_data.instruments" in equity_sql
    assert "ON CONFLICT ON CONSTRAINT uq_instrument DO NOTHING" in equity_sql
    assert "'us_equity'" in equity_sql
    assert equity_params == {"exchange": "alpaca", "symbol": "AAPL"}

    adopt_sql, adopt_params = executor.calls[2]
    assert "FROM market_data.candles" in adopt_sql
    assert "NOT IN" in adopt_sql
    assert "crypto_spot" in adopt_sql and "crypto_perp" in adopt_sql
    assert "split_part" in adopt_sql
    assert adopt_params["since"] == now - timedelta(days=90)
    assert set(adopt_params["excluded"]) == {"mock", "binance-testnet", "alpaca", "alpaca_adj"}


@pytest.mark.asyncio
@pytest.mark.unit
async def test_seed_with_empty_universe_still_adopts_crypto() -> None:
    now = datetime(2026, 7, 13, 12, 0, tzinfo=UTC)
    executor = FakeExecutor(rowcounts=[3])

    counts = await seed_instruments(executor, equity_symbols=[], now=now)

    assert counts == SeedCounts(equities_inserted=0, crypto_adopted=3)
    assert len(executor.calls) == 1, "no equity inserts expected for an empty universe"
