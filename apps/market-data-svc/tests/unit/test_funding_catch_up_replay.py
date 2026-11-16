"""Unit tests for FundingRateIngester catch-up replay on restart.

Covers the six scenarios from the task spec:
  1. No replay when lag is under 16h threshold.
  2. Replay triggers when lag exceeds 16h threshold.
  3. Replay respects the max_fetch_days safety cap (30d default).
  4. Replay is idempotent — ON CONFLICT rows are not double-inserted.
  5. Replay disabled by MARKET_DATA_FUNDING_CATCH_UP_ENABLED=False.
  6. Per-symbol dispatch — only the lagging symbol triggers a replay.

The replay path is exercised through ``FundingRateIngester.start()``
(which calls ``_run_catch_up_replay()`` synchronously before spawning
the poll loop). HTTP I/O is intercepted with AsyncMock; the DB layer
is mocked at ``get_session`` / ``session.execute``.
"""

from __future__ import annotations

import datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from market_data_svc.funding_rate_ingester import FundingRateIngester

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_ts(hours_ago: float) -> datetime.datetime:
    """Return a UTC-aware datetime ``hours_ago`` before a fixed "now"."""
    # Fixed "now" used across all tests: 2026-05-19T12:00:00Z
    now = datetime.datetime(2026, 5, 19, 12, 0, 0, tzinfo=datetime.UTC)
    return now - datetime.timedelta(hours=hours_ago)


def _make_clock(hours_ago_for_now: float = 0) -> MagicMock:
    """Return a mock clock whose ``.now()`` returns a fixed UTC datetime."""
    now = datetime.datetime(2026, 5, 19, 12, 0, 0, tzinfo=datetime.UTC)
    now = now + datetime.timedelta(hours=hours_ago_for_now)  # shift "now" if needed
    clock = MagicMock()
    clock.now.return_value = now
    clock.sleep = AsyncMock()
    return clock


def _make_session_mock(
    *,
    last_db_ts: datetime.datetime | None = None,
    insert_returning_row: bool = True,
) -> tuple[MagicMock, AsyncMock, MagicMock]:
    """Build a get_session mock that returns ``last_db_ts`` for the max query.

    The first ``session.execute`` call is the "last funding_time" query;
    subsequent calls are INSERT statements (each returns a row if
    ``insert_returning_row`` is True, simulating a fresh insert).

    Returns ``(get_session_mock, session_mock, exec_result_mock)``.
    """
    session = AsyncMock()
    session.commit = AsyncMock()

    # The DB row returned by the scalar-result query for MAX(funding_time).
    scalar_result = MagicMock()
    scalar_result.scalar.return_value = last_db_ts  # None = no rows in DB

    # INSERT result: truthy row = inserted, None = ON CONFLICT skipped.
    insert_result = MagicMock()
    insert_result.first = MagicMock(return_value=(1,) if insert_returning_row else None)

    # First call → scalar (MAX query); subsequent calls → INSERT result.
    session.execute = AsyncMock(side_effect=[scalar_result, insert_result, insert_result, insert_result])

    get_session_mock = MagicMock()
    get_session_mock.return_value.__aenter__ = AsyncMock(return_value=session)
    get_session_mock.return_value.__aexit__ = AsyncMock(return_value=None)
    return get_session_mock, session, insert_result


def _funding_row(*, symbol: str = "BTCUSDT", funding_time_ms: int | None = None) -> dict[str, Any]:
    ts_ms = funding_time_ms or 1716120000000  # 2026-05-19T12:00:00Z
    return {
        "symbol": symbol,
        "fundingTime": ts_ms,
        "fundingRate": "0.0001",
        "markPrice": "65000.00",
    }


# ---------------------------------------------------------------------------
# Test 1 — no replay when lag < threshold
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_no_replay_when_lag_under_threshold() -> None:
    """last_db_ts = 1h ago → lag 1h < 16h → no Binance call, no DB writes."""
    last_db_ts = _make_ts(hours_ago=1.0)
    get_session_mock, session, _exec = _make_session_mock(last_db_ts=last_db_ts)

    ingester = FundingRateIngester(
        symbols=["BTC-USDT"],
        catch_up_lag_threshold_hours=16.0,
        catch_up_max_fetch_days=30.0,
        catch_up_enabled=True,
    )

    async def noop_poll_loop(_self) -> None:  # noqa: ARG001
        return None

    with (
        patch("market_data_svc.funding_rate_ingester.get_clock", return_value=_make_clock()),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
        patch.object(FundingRateIngester, "_poll_loop", noop_poll_loop),
    ):
        await ingester.start()
        await ingester.stop()

    # Only the MAX(funding_time) query should have been issued — no INSERTs.
    # execute is called once for the query; commit is NOT called (no inserts).
    assert session.execute.await_count == 1
    session.commit.assert_not_awaited()


# ---------------------------------------------------------------------------
# Test 2 — replay triggers when lag > threshold
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_replay_triggers_when_lag_over_threshold() -> None:
    """last_db_ts = 24h ago → lag 24h > 16h → Binance called, rows inserted."""
    last_db_ts = _make_ts(hours_ago=24.0)

    # Binance returns 3 events to backfill.
    fake_binance_rows = [
        _funding_row(funding_time_ms=1716034200000),
        _funding_row(funding_time_ms=1716062400000),
        _funding_row(funding_time_ms=1716091200000),
    ]

    # Build a session mock with enough INSERT return values.
    session = AsyncMock()
    session.commit = AsyncMock()
    scalar_result = MagicMock()
    scalar_result.scalar.return_value = last_db_ts
    insert_result = MagicMock()
    insert_result.first = MagicMock(return_value=(1,))
    session.execute = AsyncMock(side_effect=[scalar_result] + [insert_result] * len(fake_binance_rows))
    get_session_mock = MagicMock()
    get_session_mock.return_value.__aenter__ = AsyncMock(return_value=session)
    get_session_mock.return_value.__aexit__ = AsyncMock(return_value=None)

    ingester = FundingRateIngester(
        symbols=["BTC-USDT"],
        catch_up_lag_threshold_hours=16.0,
        catch_up_max_fetch_days=30.0,
        catch_up_enabled=True,
    )

    fetch_calls: list[dict] = []

    async def fake_fetch_range(
        _self,
        _client,
        *,
        symbol: str,
        start_time_ms: int,
        end_time_ms: int,
    ) -> list[dict[str, Any]]:
        fetch_calls.append({"symbol": symbol, "start_time_ms": start_time_ms, "end_time_ms": end_time_ms})
        return fake_binance_rows

    async def noop_poll_loop(_self) -> None:  # noqa: ARG001
        return None

    with (
        patch("market_data_svc.funding_rate_ingester.get_clock", return_value=_make_clock()),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
        patch.object(FundingRateIngester, "_fetch_range", fake_fetch_range),
        patch.object(FundingRateIngester, "_poll_loop", noop_poll_loop),
    ):
        await ingester.start()
        await ingester.stop()

    # Exactly one Binance call (one symbol, one page fits 3 rows).
    assert len(fetch_calls) == 1
    assert fetch_calls[0]["symbol"] == "BTC-USDT"

    # The startTime should be at or near last_db_ts_ms.
    expected_start_ms = int(last_db_ts.timestamp() * 1000)
    assert fetch_calls[0]["start_time_ms"] == expected_start_ms

    # All 3 rows went through INSERT.
    # 1 execute for the MAX query + 3 executes for INSERTs = 4
    assert session.execute.await_count == 4
    session.commit.assert_awaited_once()


# ---------------------------------------------------------------------------
# Test 3 — replay respects max_fetch_days cap
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_replay_respects_max_fetch_days_cap() -> None:
    """last_db_ts = 60 days ago, max=30d → startTime capped to now−30d."""
    now = datetime.datetime(2026, 5, 19, 12, 0, 0, tzinfo=datetime.UTC)
    last_db_ts = now - datetime.timedelta(days=60)

    session = AsyncMock()
    session.commit = AsyncMock()
    scalar_result = MagicMock()
    scalar_result.scalar.return_value = last_db_ts
    insert_result = MagicMock()
    insert_result.first = MagicMock(return_value=(1,))
    # Return one page of results (just 1 row for simplicity).
    session.execute = AsyncMock(side_effect=[scalar_result, insert_result])
    get_session_mock = MagicMock()
    get_session_mock.return_value.__aenter__ = AsyncMock(return_value=session)
    get_session_mock.return_value.__aexit__ = AsyncMock(return_value=None)

    ingester = FundingRateIngester(
        symbols=["BTC-USDT"],
        catch_up_lag_threshold_hours=16.0,
        catch_up_max_fetch_days=30.0,
        catch_up_enabled=True,
    )

    fetch_calls: list[dict] = []

    async def fake_fetch_range(
        _self,
        _client,
        *,
        symbol: str,
        start_time_ms: int,
        end_time_ms: int,
    ) -> list[dict[str, Any]]:
        fetch_calls.append({"symbol": symbol, "start_time_ms": start_time_ms})
        return [_funding_row()]

    async def noop_poll_loop(_self) -> None:  # noqa: ARG001
        return None

    clock = MagicMock()
    clock.now.return_value = now
    clock.sleep = AsyncMock()

    with (
        patch("market_data_svc.funding_rate_ingester.get_clock", return_value=clock),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
        patch.object(FundingRateIngester, "_fetch_range", fake_fetch_range),
        patch.object(FundingRateIngester, "_poll_loop", noop_poll_loop),
    ):
        await ingester.start()
        await ingester.stop()

    assert len(fetch_calls) == 1
    # startTime must be capped to now - 30 days, NOT now - 60 days.
    cap_ts = now - datetime.timedelta(days=30)
    expected_capped_ms = int(cap_ts.timestamp() * 1000)
    actual_start_ms = fetch_calls[0]["start_time_ms"]
    # Allow 1s tolerance for rounding.
    assert abs(actual_start_ms - expected_capped_ms) <= 1000, (
        f"startTime {actual_start_ms} should be ~{expected_capped_ms} (now−30d), not now−60d"
    )


# ---------------------------------------------------------------------------
# Test 4 — replay idempotent on existing rows (ON CONFLICT DO NOTHING)
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_replay_idempotent_on_existing_rows() -> None:
    """Rows already in DB → ON CONFLICT fires → inserted count = 0."""
    last_db_ts = _make_ts(hours_ago=24.0)

    # Both INSERTs return None (ON CONFLICT skipped).
    session = AsyncMock()
    session.commit = AsyncMock()
    scalar_result = MagicMock()
    scalar_result.scalar.return_value = last_db_ts
    conflict_result = MagicMock()
    conflict_result.first = MagicMock(return_value=None)  # ON CONFLICT → no row
    # 2 fetch calls (2 pre-existing rows).
    session.execute = AsyncMock(side_effect=[scalar_result, conflict_result, conflict_result])
    get_session_mock = MagicMock()
    get_session_mock.return_value.__aenter__ = AsyncMock(return_value=session)
    get_session_mock.return_value.__aexit__ = AsyncMock(return_value=None)

    ingester = FundingRateIngester(
        symbols=["BTC-USDT"],
        catch_up_lag_threshold_hours=16.0,
        catch_up_max_fetch_days=30.0,
        catch_up_enabled=True,
    )

    two_existing_rows = [
        _funding_row(funding_time_ms=1716034200000),
        _funding_row(funding_time_ms=1716062400000),
    ]

    async def fake_fetch_range(_self, _client, *, symbol, start_time_ms, end_time_ms):  # noqa: ARG001
        return two_existing_rows

    async def noop_poll_loop(_self) -> None:  # noqa: ARG001
        return None

    with (
        patch("market_data_svc.funding_rate_ingester.get_clock", return_value=_make_clock()),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
        patch.object(FundingRateIngester, "_fetch_range", fake_fetch_range),
        patch.object(FundingRateIngester, "_poll_loop", noop_poll_loop),
    ):
        await ingester.start()
        await ingester.stop()

    # Both rows were attempted — dedup happens at DB level.
    # 1 execute for MAX query + 2 execute for INSERTs = 3.
    assert session.execute.await_count == 3
    # commit still called (even if 0 new rows inserted, we commit the session).
    session.commit.assert_awaited_once()


# ---------------------------------------------------------------------------
# Test 5 — replay disabled by flag
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_replay_disabled_by_flag() -> None:
    """MARKET_DATA_FUNDING_CATCH_UP_ENABLED=False → no replay, no DB query."""
    last_db_ts = _make_ts(hours_ago=96.0)  # 4 days — would trigger if enabled

    session = AsyncMock()
    session.commit = AsyncMock()
    session.execute = AsyncMock()
    get_session_mock = MagicMock()
    get_session_mock.return_value.__aenter__ = AsyncMock(return_value=session)
    get_session_mock.return_value.__aexit__ = AsyncMock(return_value=None)

    ingester = FundingRateIngester(
        symbols=["BTC-USDT"],
        catch_up_lag_threshold_hours=16.0,
        catch_up_max_fetch_days=30.0,
        catch_up_enabled=False,  # DISABLED
    )

    fetch_calls: list = []

    async def fake_fetch_range(_self, _client, **kwargs):  # noqa: ARG001
        fetch_calls.append(kwargs)
        return []

    async def noop_poll_loop(_self) -> None:  # noqa: ARG001
        return None

    with (
        patch("market_data_svc.funding_rate_ingester.get_clock", return_value=_make_clock()),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
        patch.object(FundingRateIngester, "_fetch_range", fake_fetch_range),
        patch.object(FundingRateIngester, "_poll_loop", noop_poll_loop),
    ):
        await ingester.start()
        await ingester.stop()

    # No Binance fetch and no DB queries at all.
    assert len(fetch_calls) == 0
    session.execute.assert_not_awaited()


# ---------------------------------------------------------------------------
# Test 6 — per-symbol dispatch (only lagging symbol replayed)
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_replay_per_symbol() -> None:
    """Mixed lag: BTC-USDT 1h (OK), ETH-USDT 24h (lagging) → only ETH replayed."""
    now = datetime.datetime(2026, 5, 19, 12, 0, 0, tzinfo=datetime.UTC)
    btc_last = now - datetime.timedelta(hours=1)  # 1h lag → below threshold
    eth_last = now - datetime.timedelta(hours=24)  # 24h lag → above threshold

    btc_scalar = MagicMock()
    btc_scalar.scalar.return_value = btc_last
    eth_scalar = MagicMock()
    eth_scalar.scalar.return_value = eth_last
    eth_insert = MagicMock()
    eth_insert.first = MagicMock(return_value=(1,))

    session = AsyncMock()
    session.commit = AsyncMock()
    # Two MAX queries (one per symbol) + one INSERT (ETH row).
    session.execute = AsyncMock(side_effect=[btc_scalar, eth_scalar, eth_insert])
    get_session_mock = MagicMock()
    get_session_mock.return_value.__aenter__ = AsyncMock(return_value=session)
    get_session_mock.return_value.__aexit__ = AsyncMock(return_value=None)

    ingester = FundingRateIngester(
        symbols=["BTC-USDT", "ETH-USDT"],
        catch_up_lag_threshold_hours=16.0,
        catch_up_max_fetch_days=30.0,
        catch_up_enabled=True,
    )

    fetch_calls: list[dict] = []

    async def fake_fetch_range(_self, _client, *, symbol, start_time_ms, end_time_ms):  # noqa: ARG001
        fetch_calls.append({"symbol": symbol})
        if symbol == "ETH-USDT":
            return [_funding_row(symbol="ETHUSDT")]
        return []  # BTC should not be called — but guard just in case

    async def noop_poll_loop(_self) -> None:  # noqa: ARG001
        return None

    clock = MagicMock()
    clock.now.return_value = now
    clock.sleep = AsyncMock()

    with (
        patch("market_data_svc.funding_rate_ingester.get_clock", return_value=clock),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
        patch.object(FundingRateIngester, "_fetch_range", fake_fetch_range),
        patch.object(FundingRateIngester, "_poll_loop", noop_poll_loop),
    ):
        await ingester.start()
        await ingester.stop()

    # Only ETH triggered a Binance fetch — BTC was under the threshold.
    assert len(fetch_calls) == 1
    assert fetch_calls[0]["symbol"] == "ETH-USDT"

    # 2 MAX queries + 1 INSERT = 3 execute calls.
    assert session.execute.await_count == 3
    session.commit.assert_awaited_once()
