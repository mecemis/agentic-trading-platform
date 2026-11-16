"""Equity (Alpaca) backfill path — venue-aware planning + fetch/store.

Pins that the operator backfill treats equity venues correctly: native 1d
serving, session-aware candle counts (not the 24/7 "8,760/yr" over-count), and
an Alpaca fetch/store that reuses the live adapter's session-aware mapping and
drops the still-forming bar.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from market_data_svc.backfill.alpaca_fetch import store_chunk_alpaca
from market_data_svc.backfill.planning import expected_candle_count, resolve_stored_interval

from platform_models import get_calendar

pytestmark = pytest.mark.unit


# --- planning: native interval + session-aware count -------------------------


def test_equity_serves_1d_natively_crypto_aggregates() -> None:
    assert resolve_stored_interval("1d", exchange="alpaca") == "1d"  # native daily
    assert resolve_stored_interval("1h", exchange="alpaca") == "1h"
    assert resolve_stored_interval("1d", exchange="binance") == "1h"  # crypto unchanged


def test_equity_5m_rejected() -> None:
    from market_data_svc.backfill.planning import BackfillPlanError

    with pytest.raises(BackfillPlanError):
        resolve_stored_interval("5m", exchange="alpaca")  # equities ingest 1h + 1d only


def test_equity_daily_count_is_trading_sessions_not_calendar_days() -> None:
    # 2026-07-13 Mon → 2026-07-20 Mon: 5 NYSE sessions (Mon–Fri), no holiday.
    start = datetime(2026, 7, 13, tzinfo=UTC)
    end = datetime(2026, 7, 20, tzinfo=UTC)
    assert expected_candle_count(start, end, "1d", exchange="alpaca") == 5
    # 1h ≈ 7 RTH bars per session.
    assert expected_candle_count(start, end, "1h", exchange="alpaca") == 35
    # Crypto is 24/7: the same week is 7×24 = 168 hourly buckets (unchanged).
    assert expected_candle_count(start, end, "1h", exchange="binance") == 168


# --- alpaca store: session-aware mapping + drop the forming bar ---------------


def _mock_session(existing: int) -> MagicMock:
    result = MagicMock()
    result.scalar.return_value = existing
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    session.commit = AsyncMock()
    return session


def _bar(iso: str, close: float) -> dict[str, object]:
    return {"t": iso, "o": 200.0, "h": 201.0, "l": 199.0, "c": close, "v": 1000.0, "n": 50, "vw": 200.2}


@pytest.mark.asyncio
async def test_store_chunk_alpaca_drops_forming_bar_and_inserts_closed() -> None:
    cal = get_calendar("alpaca")
    # 1h bars: close_time = open + 1h. now between the two closes → 2nd is forming.
    bars = [
        _bar("2026-07-15T14:00:00Z", 200.5),  # closes 15:00Z — closed
        _bar("2026-07-15T15:00:00Z", 200.9),  # closes 16:00Z — still forming
    ]
    now_ms = int(datetime(2026, 7, 15, 15, 30, tzinfo=UTC).timestamp() * 1000)
    session = _mock_session(existing=0)

    outcome = await store_chunk_alpaca(
        session, bars, symbol="AAPL", interval="1h", exchange="alpaca", now_ms=now_ms, calendar=cal
    )

    assert outcome.dropped_open == 1
    assert outcome.candles_written_attempt == 1
    assert outcome.inserted == 1
    # Only the closed bar reached INSERT, stored under exchange='alpaca'.
    (_sql, payloads), _ = session.execute.call_args
    assert len(payloads) == 1
    assert payloads[0]["exchange"] == "alpaca"
    assert payloads[0]["symbol"] == "AAPL"
    assert str(payloads[0]["close"]) == "200.5"


@pytest.mark.asyncio
async def test_store_chunk_alpaca_empty_is_noop() -> None:
    session = _mock_session(existing=0)
    outcome = await store_chunk_alpaca(
        session, [], symbol="AAPL", interval="1d", exchange="alpaca", now_ms=0, calendar=get_calendar("alpaca")
    )
    assert outcome.inserted == 0
    session.execute.assert_not_called()
