"""Unit tests for candle coverage + interior-gap analysis (stub executor)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from market_data_svc.backfill.coverage import fetch_coverage, find_interior_gaps
from market_data_svc.backfill.planning import Gap


def _dt(y: int, m: int, d: int, h: int = 0) -> datetime:
    return datetime(y, m, d, h, tzinfo=UTC)


class _StubResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def all(self) -> list[Any]:
        return self._rows


class _StubExecutor:
    """Captures the last params and returns a canned result."""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows
        self.last_params: dict[str, Any] | None = None

    async def execute(self, _statement: Any, params: Any = None, /) -> _StubResult:
        self.last_params = params
        return _StubResult(self._rows)


@pytest.mark.asyncio
async def test_fetch_coverage_maps_min_max_count() -> None:
    ex = _StubExecutor([(_dt(2025, 6, 1), _dt(2026, 7, 1), 9000)])
    cov = await fetch_coverage(ex, exchange="binance", symbol="BTC-USDT", stored_interval="1h")
    assert cov.first_open_time == _dt(2025, 6, 1)
    assert cov.last_open_time == _dt(2026, 7, 1)
    assert cov.candle_count == 9000
    assert ex.last_params == {"exchange": "binance", "symbol": "BTC-USDT", "interval": "1h"}


@pytest.mark.asyncio
async def test_fetch_coverage_empty_series() -> None:
    ex = _StubExecutor([(None, None, 0)])
    cov = await fetch_coverage(ex, exchange="binance", symbol="NEW-USDT", stored_interval="1h")
    assert cov.is_empty
    assert cov.candle_count == 0


@pytest.mark.asyncio
async def test_fetch_coverage_no_row() -> None:
    ex = _StubExecutor([])
    cov = await fetch_coverage(ex, exchange="binance", symbol="X-USDT", stored_interval="1h")
    assert cov.is_empty


@pytest.mark.asyncio
async def test_find_interior_gaps_maps_missing_range() -> None:
    # A hole between the 01:00 candle and the 05:00 candle (1h interval):
    # present_before=01:00, present_after=05:00 → missing [02:00, 05:00).
    ex = _StubExecutor([(_dt(2026, 1, 1, 1), _dt(2026, 1, 1, 5))])
    gaps = await find_interior_gaps(
        ex,
        exchange="binance",
        symbol="BTC-USDT",
        stored_interval="1h",
        start=_dt(2026, 1, 1),
        end=_dt(2026, 1, 2),
    )
    assert gaps == [Gap(start=_dt(2026, 1, 1, 2), end=_dt(2026, 1, 1, 5))]
    assert ex.last_params is not None
    assert ex.last_params["interval_seconds"] == 3600


@pytest.mark.asyncio
async def test_find_interior_gaps_none_when_contiguous() -> None:
    ex = _StubExecutor([])
    gaps = await find_interior_gaps(
        ex,
        exchange="binance",
        symbol="BTC-USDT",
        stored_interval="1h",
        start=_dt(2026, 1, 1),
        end=_dt(2026, 1, 2),
    )
    assert gaps == []
