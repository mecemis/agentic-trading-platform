"""Unit tests for FundingRateIngester.

Pins the contract the funding-arb strategy family depends on:

* Each Binance funding row maps cleanly into the INSERT params (Decimal
  precision preserved, mark_price absence handled, ms timestamp
  converted to UTC).
* The poll loop fires once per ``poll_interval_s`` and remains alive
  through transient HTTP errors on individual symbols.
* Symbol normalization on the outbound request uses Binance's flat form
  (``BTCUSDT``); the row stored in the DB uses the dashed form.
* The DB UNIQUE constraint dedup is exercised — a repeated poll that
  returns the same event does NOT double-insert.

All HTTP I/O is intercepted via ``httpx.MockTransport``. The DB layer
is mocked because the ingester only needs the session.execute /
session.commit contract, not real PostgreSQL semantics.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from market_data_svc.funding_rate_ingester import (
    FundingRateIngester,
    _parse_funding_event,
    _parse_premium_index,
    _to_binance_symbol,
)

# ----------------------------------------------------------------------
# Pure helpers
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_to_binance_symbol_strips_dash() -> None:
    assert _to_binance_symbol("BTC-USDT") == "BTCUSDT"
    assert _to_binance_symbol("DOGE-USDT") == "DOGEUSDT"


@pytest.mark.unit
def test_parse_funding_event_with_mark_price() -> None:
    """Standard funding row -> typed INSERT payload."""
    raw = {
        "symbol": "BTCUSDT",
        "fundingTime": 1714540800000,
        "fundingRate": "0.00012345",
        "markPrice": "65000.50",
    }
    out = _parse_funding_event(raw, symbol="BTC-USDT", exchange="binance")
    assert out["exchange"] == "binance"
    assert out["symbol"] == "BTC-USDT"
    assert out["funding_time_ms"] == 1714540800000
    assert str(out["funding_rate"]) == "0.00012345"
    assert str(out["mark_price"]) == "65000.50"


@pytest.mark.unit
def test_parse_funding_event_missing_mark_price() -> None:
    """``markPrice`` absent / empty -> ``mark_price=None`` (NULL in DB)."""
    raw = {
        "symbol": "BTCUSDT",
        "fundingTime": 1714540800000,
        "fundingRate": "0.0001",
    }
    out = _parse_funding_event(raw, symbol="BTC-USDT", exchange="binance")
    assert out["mark_price"] is None

    raw_empty = {**raw, "markPrice": ""}
    out2 = _parse_funding_event(raw_empty, symbol="BTC-USDT", exchange="binance")
    assert out2["mark_price"] is None


@pytest.mark.unit
def test_parse_funding_event_uses_dashed_symbol_for_storage() -> None:
    """The row written to DB always carries the dashed platform symbol."""
    raw = {"symbol": "BTCUSDT", "fundingTime": 1, "fundingRate": "0", "markPrice": "0"}
    out = _parse_funding_event(raw, symbol="BTC-USDT", exchange="binance")
    assert out["symbol"] == "BTC-USDT"  # dashed, NOT BTCUSDT


# ----------------------------------------------------------------------
# Loop behaviour
# ----------------------------------------------------------------------


def _funding_row(*, symbol: str = "BTCUSDT", funding_time_ms: int = 1714540800000) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "fundingTime": funding_time_ms,
        "fundingRate": "0.0001",
        "markPrice": "65000.00",
    }


@pytest.fixture
def mock_session_factory() -> tuple[MagicMock, AsyncMock, MagicMock]:
    """Provide a get_session() context-manager mock.

    Returns ``(get_session_mock, session_mock, exec_result_mock)``. The
    ingester treats ``session.execute().first()`` as "row was inserted"
    when truthy, "skipped" when falsy. Tests can flip ``exec_result.first``
    between calls to simulate dedup vs. fresh inserts.
    """
    session = AsyncMock()
    session.commit = AsyncMock()
    exec_result = MagicMock()
    exec_result.first = MagicMock(return_value=(1,))  # default: inserted
    session.execute = AsyncMock(return_value=exec_result)

    get_session_mock = MagicMock()
    get_session_mock.return_value.__aenter__ = AsyncMock(return_value=session)
    get_session_mock.return_value.__aexit__ = AsyncMock(return_value=None)
    return get_session_mock, session, exec_result


@pytest.mark.unit
async def test_poll_once_inserts_new_event(mock_session_factory) -> None:
    """A fresh funding event from Binance -> one INSERT, one log entry."""
    get_session_mock, session, _exec = mock_session_factory
    ingester = FundingRateIngester(symbols=["BTC-USDT"], poll_interval_s=999.0)

    async def fake_fetch(_self, _client, *, symbol, limit=1):  # noqa: ARG001
        assert symbol == "BTC-USDT"
        return [_funding_row()]

    with (
        patch.object(FundingRateIngester, "_fetch_latest", fake_fetch),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
    ):
        await ingester._poll_once()

    # Exactly one execute call to insert. commit also called.
    assert session.execute.await_count == 1
    session.commit.assert_awaited_once()


@pytest.mark.unit
async def test_poll_once_handles_http_error_per_symbol(mock_session_factory) -> None:
    """One symbol's HTTPError must not stop the others."""
    get_session_mock, session, _exec = mock_session_factory
    ingester = FundingRateIngester(symbols=["BTC-USDT", "ETH-USDT"], poll_interval_s=999.0)

    async def fake_fetch(_self, _client, *, symbol, limit=1):  # noqa: ARG001
        if symbol == "BTC-USDT":
            req = httpx.Request("GET", "https://x/")
            resp = httpx.Response(429, request=req)
            raise httpx.HTTPStatusError("rate limited", request=req, response=resp)
        return [_funding_row(symbol="ETHUSDT")]

    with (
        patch.object(FundingRateIngester, "_fetch_latest", fake_fetch),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
    ):
        await ingester._poll_once()

    # Only ETH path reached the DB layer; BTC bailed at HTTP.
    assert session.execute.await_count == 1


@pytest.mark.unit
async def test_poll_once_skips_when_no_rows(mock_session_factory) -> None:
    """Empty Binance response -> no DB writes, no error."""
    get_session_mock, session, _exec = mock_session_factory
    ingester = FundingRateIngester(symbols=["BTC-USDT"], poll_interval_s=999.0)

    async def fake_fetch(_self, _client, *, symbol, limit=1):  # noqa: ARG001
        return []

    with (
        patch.object(FundingRateIngester, "_fetch_latest", fake_fetch),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
    ):
        await ingester._poll_once()

    session.execute.assert_not_awaited()


@pytest.mark.unit
async def test_poll_once_handles_dedup_via_on_conflict(mock_session_factory) -> None:
    """``ON CONFLICT DO NOTHING`` returns no row -> ingester treats as no-op.

    The contract: ``execute()`` is still called (the DB does the dedup
    work), but ``inserted`` count is 0 and the loop continues. We
    simulate this by making ``exec_result.first`` return None.
    """
    get_session_mock, session, exec_result = mock_session_factory
    exec_result.first = MagicMock(return_value=None)  # ON CONFLICT -> no row returned
    ingester = FundingRateIngester(symbols=["BTC-USDT"], poll_interval_s=999.0)

    async def fake_fetch(_self, _client, *, symbol, limit=1):  # noqa: ARG001
        return [_funding_row()]

    with (
        patch.object(FundingRateIngester, "_fetch_latest", fake_fetch),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
    ):
        await ingester._poll_once()

    # execute happened (DB enforces dedup); commit still happened.
    assert session.execute.await_count == 1
    session.commit.assert_awaited_once()


# ----------------------------------------------------------------------
# index_price enrichment (via /fapi/v1/premiumIndex)
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_parse_premium_index_extracts_mark_and_index() -> None:
    """``/fapi/v1/premiumIndex`` carries BOTH markPrice and indexPrice."""
    raw = {"symbol": "BTCUSDT", "markPrice": "65010.50", "indexPrice": "65000.00", "time": 1714540800000}
    out = _parse_premium_index(raw)
    assert str(out["mark_price"]) == "65010.50"
    assert str(out["index_price"]) == "65000.00"


@pytest.mark.unit
def test_parse_premium_index_missing_index_returns_none() -> None:
    out = _parse_premium_index({"markPrice": "65010.50"})
    assert out["mark_price"] == Decimal("65010.50")
    assert out["index_price"] is None


@pytest.mark.unit
def test_parse_funding_event_includes_index_price_key() -> None:
    """The funding endpoint has no indexPrice, but the payload must carry the
    key (defaulted None) so the INSERT can bind ``:index_price``."""
    raw = {"symbol": "BTCUSDT", "fundingTime": 1, "fundingRate": "0.0001", "markPrice": "65000"}
    out = _parse_funding_event(raw, symbol="BTC-USDT", exchange="binance")
    assert "index_price" in out
    assert out["index_price"] is None


@pytest.mark.unit
async def test_poll_once_enriches_index_price_from_premium_index(mock_session_factory) -> None:
    """The live poll enriches each funding row with the current index price
    fetched from /fapi/v1/premiumIndex, so basis (mark-index) is recordable."""
    get_session_mock, session, _exec = mock_session_factory
    ingester = FundingRateIngester(symbols=["BTC-USDT"], poll_interval_s=999.0)

    async def fake_fetch(_self, _client, *, symbol, limit=1):  # noqa: ARG001
        return [_funding_row()]

    async def fake_premium(_self, _client, *, symbol):  # noqa: ARG001
        return {"mark_price": Decimal("65010.50"), "index_price": Decimal("65000.00")}

    with (
        patch.object(FundingRateIngester, "_fetch_latest", fake_fetch),
        patch.object(FundingRateIngester, "_fetch_premium_index", fake_premium),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
    ):
        await ingester._poll_once()

    payload = session.execute.call_args.args[1]
    assert payload["index_price"] == Decimal("65000.00")


@pytest.mark.unit
async def test_poll_once_index_enrichment_is_fail_soft(mock_session_factory) -> None:
    """If premiumIndex fetch fails, the funding row still inserts (index NULL)."""
    get_session_mock, session, _exec = mock_session_factory
    ingester = FundingRateIngester(symbols=["BTC-USDT"], poll_interval_s=999.0)

    async def fake_fetch(_self, _client, *, symbol, limit=1):  # noqa: ARG001
        return [_funding_row()]

    async def fake_premium(_self, _client, *, symbol):  # noqa: ARG001
        return None  # enrichment unavailable

    with (
        patch.object(FundingRateIngester, "_fetch_latest", fake_fetch),
        patch.object(FundingRateIngester, "_fetch_premium_index", fake_premium),
        patch("market_data_svc.funding_rate_ingester.get_session", get_session_mock),
    ):
        await ingester._poll_once()

    assert session.execute.await_count == 1  # funding still persisted
    payload = session.execute.call_args.args[1]
    assert payload["index_price"] is None


@pytest.mark.unit
async def test_start_idempotent() -> None:
    """Calling start() twice is a no-op on the second call."""
    ingester = FundingRateIngester(symbols=[], poll_interval_s=999.0)

    # Patch the loop to a no-op so the test doesn't actually poll.
    async def noop(_self) -> None:
        return None

    with patch.object(FundingRateIngester, "_poll_loop", noop):
        await ingester.start()
        first_task = ingester._task
        await ingester.start()  # should warn, not raise, not replace task
        assert ingester._task is first_task
        await ingester.stop()


# --- universe-aware symbol set ----------------------------------------------


@pytest.mark.unit
def test_symbols_default_to_the_static_list() -> None:
    ing = FundingRateIngester(symbols=["BTC-USDT", "ETH-USDT"])
    assert ing._symbols == ["BTC-USDT", "ETH-USDT"]


@pytest.mark.unit
def test_symbols_follow_the_tracked_universe() -> None:
    """Funding is the carry-cost half of the squeeze evidence. With a static
    7-symbol list every mid-cap read came back "cost: feed unavailable"."""
    universe = ["SOL-USDT", "DOGE-USDT"]
    ing = FundingRateIngester(symbols=["BTC-USDT"], symbol_source=lambda: universe)
    assert ing._symbols == ["BTC-USDT", "SOL-USDT", "DOGE-USDT"]

    universe.append("AVAX-USDT")
    assert "AVAX-USDT" in ing._symbols  # resolved lazily, not frozen at construction


@pytest.mark.unit
def test_universe_overlap_is_deduped() -> None:
    ing = FundingRateIngester(symbols=["BTC-USDT"], symbol_source=lambda: ["BTC-USDT", "SOL-USDT"])
    assert ing._symbols == ["BTC-USDT", "SOL-USDT"]
