"""Unit tests for market_data_svc.candle_query — pure query logic.

Covers parameter validation, bucket boundary math, window resolution
(clamping, partial-bucket exclusion), and page assembly (ordering,
cursor, has_more, bounded-scan fallback) using a stub executor. The SQL
itself is exercised against real TimescaleDB in
tests/integration/test_candle_query_db.py.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from market_data_svc.candle_query import (
    DEFAULT_LIMIT,
    HISTORY_FLOOR,
    MAX_LIMIT,
    SUPPORTED_INTERVALS,
    WINDOW_SLACK,
    CandleQueryError,
    build_query,
    ceil_bucket,
    fetch_candles,
    floor_bucket,
    resolve_window,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 7, 2, 12, 34, 56, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Interval registry
# ---------------------------------------------------------------------------


def test_supported_intervals_registry() -> None:
    # Stale since 30m was added and never updated; 1w joins it here.
    assert set(SUPPORTED_INTERVALS) == {"1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w"}
    # Native = stored as-is; aggregate = derived from a finer stored interval.
    assert SUPPORTED_INTERVALS["1m"].source_interval is None
    assert SUPPORTED_INTERVALS["5m"].source_interval is None
    assert SUPPORTED_INTERVALS["1h"].source_interval is None
    assert SUPPORTED_INTERVALS["15m"].source_interval == "1m"
    assert SUPPORTED_INTERVALS["4h"].source_interval == "1h"
    assert SUPPORTED_INTERVALS["1d"].source_interval == "1h"
    assert SUPPORTED_INTERVALS["30m"].source_interval == "5m"
    assert SUPPORTED_INTERVALS["1w"].source_interval == "1d"
    assert SUPPORTED_INTERVALS["4h"].duration == timedelta(hours=4)


# ---------------------------------------------------------------------------
# build_query validation
# ---------------------------------------------------------------------------


def test_build_query_defaults() -> None:
    q = build_query(symbol="BTC-USDT", exchange="binance", interval="5m")
    assert q.symbol == "BTC-USDT"
    assert q.exchange == "binance"
    assert q.interval == "5m"
    assert q.from_time is None
    assert q.to_time is None
    assert q.limit == DEFAULT_LIMIT


def test_build_query_coerces_naive_datetimes_to_utc() -> None:
    q = build_query(
        symbol="BTC-USDT",
        exchange="binance",
        interval="1h",
        from_time=datetime(2026, 1, 1, 0, 0, 0),  # noqa: DTZ001 — naive on purpose
        to_time=datetime(2026, 2, 1, 0, 0, 0),  # noqa: DTZ001
    )
    assert q.from_time == datetime(2026, 1, 1, tzinfo=UTC)
    assert q.to_time == datetime(2026, 2, 1, tzinfo=UTC)


def test_build_query_rejects_unknown_interval() -> None:
    with pytest.raises(CandleQueryError, match="interval"):
        build_query(symbol="BTC-USDT", exchange="binance", interval="3m")


@pytest.mark.parametrize("limit", [0, -5, MAX_LIMIT + 1])
def test_build_query_rejects_bad_limit(limit: int) -> None:
    with pytest.raises(CandleQueryError, match="limit"):
        build_query(symbol="BTC-USDT", exchange="binance", interval="1m", limit=limit)


def test_build_query_rejects_from_not_before_to() -> None:
    t = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(CandleQueryError, match="from"):
        build_query(symbol="BTC-USDT", exchange="binance", interval="1m", from_time=t, to_time=t)


@pytest.mark.parametrize(("symbol", "exchange"), [("", "binance"), ("  ", "binance"), ("BTC-USDT", "")])
def test_build_query_rejects_blank_symbol_or_exchange(symbol: str, exchange: str) -> None:
    with pytest.raises(CandleQueryError):
        build_query(symbol=symbol, exchange=exchange, interval="1m")


# ---------------------------------------------------------------------------
# Bucket boundary math — must agree with PostgreSQL time_bucket()
# ---------------------------------------------------------------------------


def test_floor_and_ceil_bucket_4h() -> None:
    t = datetime(2026, 7, 2, 10, 30, tzinfo=UTC)
    assert floor_bucket(t, timedelta(hours=4)) == datetime(2026, 7, 2, 8, 0, tzinfo=UTC)
    assert ceil_bucket(t, timedelta(hours=4)) == datetime(2026, 7, 2, 12, 0, tzinfo=UTC)


def test_floor_and_ceil_bucket_at_exact_boundary() -> None:
    t = datetime(2026, 7, 2, 8, 0, tzinfo=UTC)
    assert floor_bucket(t, timedelta(hours=4)) == t
    assert ceil_bucket(t, timedelta(hours=4)) == t


def test_floor_bucket_1d_is_utc_midnight() -> None:
    t = datetime(2026, 7, 2, 23, 59, 59, tzinfo=UTC)
    assert floor_bucket(t, timedelta(days=1)) == datetime(2026, 7, 2, tzinfo=UTC)


def test_floor_bucket_15m() -> None:
    t = datetime(2026, 7, 2, 10, 37, tzinfo=UTC)
    assert floor_bucket(t, timedelta(minutes=15)) == datetime(2026, 7, 2, 10, 30, tzinfo=UTC)
    assert ceil_bucket(t, timedelta(minutes=15)) == datetime(2026, 7, 2, 10, 45, tzinfo=UTC)


# ---------------------------------------------------------------------------
# resolve_window
# ---------------------------------------------------------------------------


def test_resolve_window_native_defaults_to_now() -> None:
    q = build_query(symbol="BTC-USDT", exchange="binance", interval="5m", limit=600)
    w = resolve_window(q, now=NOW)
    assert w is not None
    assert w.to_time == NOW
    assert w.from_time is None
    assert w.scan_from == NOW - timedelta(minutes=5) * 600 * WINDOW_SLACK


def test_resolve_window_native_clamps_future_to_now() -> None:
    q = build_query(
        symbol="BTC-USDT",
        exchange="binance",
        interval="1m",
        to_time=NOW + timedelta(days=30),
    )
    w = resolve_window(q, now=NOW)
    assert w is not None
    assert w.to_time == NOW


def test_resolve_window_native_respects_user_from_inside_window() -> None:
    from_t = NOW - timedelta(hours=1)
    q = build_query(symbol="BTC-USDT", exchange="binance", interval="5m", from_time=from_t, limit=600)
    w = resolve_window(q, now=NOW)
    assert w is not None
    assert w.from_time == from_t
    assert w.scan_from == from_t  # user bound tighter than the scan window


def test_resolve_window_aggregate_excludes_in_progress_bucket() -> None:
    # NOW = 12:34:56 → the 12:00-16:00 4h bucket has not fully elapsed.
    q = build_query(symbol="BTC-USDT", exchange="binance", interval="4h")
    w = resolve_window(q, now=NOW)
    assert w is not None
    assert w.to_time == datetime(2026, 7, 2, 12, 0, tzinfo=UTC)


def test_resolve_window_aggregate_aligns_user_bounds() -> None:
    q = build_query(
        symbol="BTC-USDT",
        exchange="binance",
        interval="4h",
        from_time=datetime(2026, 7, 1, 10, 30, tzinfo=UTC),
        to_time=datetime(2026, 7, 2, 10, 30, tzinfo=UTC),
    )
    w = resolve_window(q, now=NOW)
    assert w is not None
    # from ceiled to the next bucket start; to floored to the last complete boundary
    assert w.from_time == datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    assert w.to_time == datetime(2026, 7, 2, 8, 0, tzinfo=UTC)


def test_resolve_window_returns_none_when_range_collapses() -> None:
    q = build_query(
        symbol="BTC-USDT",
        exchange="binance",
        interval="1d",
        from_time=datetime(2026, 7, 2, 0, 30, tzinfo=UTC),
        to_time=datetime(2026, 7, 2, 12, 0, tzinfo=UTC),
    )
    # from ceils to 2026-07-03, to floors to 2026-07-02 → empty by construction
    assert resolve_window(q, now=NOW) is None


# ---------------------------------------------------------------------------
# fetch_candles — stub executor
# ---------------------------------------------------------------------------


def _row(open_time: datetime, price: str = "100.5") -> tuple[Any, ...]:
    p = Decimal(price)
    return (open_time, p, p + 1, p - 1, p, Decimal("10.5"), Decimal("1050.25"), 42)


class _StubResult:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[Any, ...]]:
        return self._rows


class _StubExecutor:
    """Records execute() calls; returns one canned page per call."""

    def __init__(self, pages: list[list[tuple[Any, ...]]]) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._pages = pages

    async def execute(self, statement: Any, params: Any = None) -> _StubResult:
        self.calls.append((str(statement), dict(params or {})))
        index = min(len(self.calls) - 1, len(self._pages) - 1)
        return _StubResult(self._pages[index])


async def test_fetch_candles_returns_ascending_floats() -> None:
    t0 = NOW.replace(second=0, microsecond=0, minute=30)
    rows_desc = [_row(t0 - timedelta(minutes=5) * i) for i in range(3)]
    executor = _StubExecutor([rows_desc])
    # from_time == scan bound → an underfilled page cannot trigger the fallback
    q = build_query(symbol="BTC-USDT", exchange="binance", interval="5m", limit=10, from_time=NOW - timedelta(hours=1))

    page = await fetch_candles(executor, q, now=NOW)

    times = [c.open_time for c in page.candles]
    assert times == sorted(times)
    assert isinstance(page.candles[0].open, float)
    assert page.candles[0].trade_count == 42
    assert page.source == "native"
    assert page.source_interval is None
    assert page.has_more is False  # fewer rows than limit
    assert page.next_before == times[0]
    assert page.fallback_used is False


async def test_fetch_candles_has_more_when_page_full() -> None:
    t0 = NOW.replace(second=0, microsecond=0, minute=30)
    rows_desc = [_row(t0 - timedelta(minutes=5) * i) for i in range(4)]
    executor = _StubExecutor([rows_desc])
    q = build_query(symbol="BTC-USDT", exchange="binance", interval="5m", limit=4)

    page = await fetch_candles(executor, q, now=NOW)

    assert page.has_more is True
    assert len(executor.calls) == 1


async def test_fetch_candles_falls_back_to_full_history_when_window_underfilled() -> None:
    t0 = NOW.replace(second=0, microsecond=0, minute=30)
    short = [_row(t0)]
    full = [_row(t0 - timedelta(minutes=5) * i) for i in range(4)]
    executor = _StubExecutor([short, full])
    q = build_query(symbol="BTC-USDT", exchange="binance", interval="5m", limit=4)

    page = await fetch_candles(executor, q, now=NOW)

    assert len(executor.calls) == 2
    assert executor.calls[1][1]["from_time"] == HISTORY_FLOOR
    assert page.fallback_used is True
    assert len(page.candles) == 4


async def test_fetch_candles_no_fallback_when_user_from_equals_scan_from() -> None:
    from_t = NOW - timedelta(minutes=30)
    executor = _StubExecutor([[_row(NOW - timedelta(minutes=10))]])
    q = build_query(symbol="BTC-USDT", exchange="binance", interval="5m", from_time=from_t, limit=600)

    page = await fetch_candles(executor, q, now=NOW)

    # The user bound was already the scan bound — nothing wider to scan.
    assert len(executor.calls) == 1
    assert page.fallback_used is False


async def test_fetch_candles_aggregate_uses_time_bucket_on_source_interval() -> None:
    executor = _StubExecutor([[_row(datetime(2026, 7, 2, 8, 0, tzinfo=UTC))]])
    q = build_query(symbol="BTC-USDT", exchange="binance", interval="4h", limit=10)

    page = await fetch_candles(executor, q, now=NOW)

    sql, params = executor.calls[0]
    assert "time_bucket" in sql
    assert params["interval"] == "1h"  # scans the stored source interval
    assert page.source == "aggregate"
    assert page.source_interval == "1h"


async def test_fetch_candles_empty_page() -> None:
    executor = _StubExecutor([[]])
    q = build_query(symbol="NOPE-USDT", exchange="binance", interval="1m", limit=100)

    page = await fetch_candles(executor, q, now=NOW)

    assert page.candles == ()
    assert page.has_more is False
    assert page.next_before is None


async def test_fetch_candles_collapsed_window_short_circuits() -> None:
    executor = _StubExecutor([[]])
    q = build_query(
        symbol="BTC-USDT",
        exchange="binance",
        interval="1d",
        from_time=datetime(2026, 7, 2, 0, 30, tzinfo=UTC),
        to_time=datetime(2026, 7, 2, 12, 0, tzinfo=UTC),
    )

    page = await fetch_candles(executor, q, now=NOW)

    assert page.candles == ()
    assert executor.calls == []  # no query issued at all


@pytest.mark.unit
def test_a_weekly_interval_aggregates_from_the_stored_daily_series() -> None:
    """Weekly exists for venues whose 1d is STORED. For crypto the daily series
    is itself derived from 1h, so a weekly bucket there would read a sparse
    table — which is why the dashboard offers it on the native-daily venues
    alone rather than everywhere the server can serve it.

    time_bucket's origin (2000-01-03) is a Monday, so the buckets are trading
    weeks rather than arbitrary seven-day blocks.
    """
    spec = SUPPORTED_INTERVALS["1w"]
    assert spec.duration == timedelta(days=7)
    assert spec.source_interval == "1d"
