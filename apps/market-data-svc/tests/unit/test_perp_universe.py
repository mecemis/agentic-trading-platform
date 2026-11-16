"""Unit tests for the liquidity-ranked perp universe selection.

The selection rules are what keep junk out of a table whose consumers assume
perp semantics, so each is pinned:
* dated delivery contracts and non-TRADING symbols never enter;
* ranking is by 24h quote volume (NOT open interest — ranking by the signal
  being measured would bias membership toward the state being looked for);
* ties break deterministically, so the universe does not reshuffle between
  refreshes for no reason;
* a venue failure is distinguishable from an empty result.
"""

from __future__ import annotations

import httpx
import pytest
from market_data_svc.perp_universe import (
    fetch_perp_universe,
    rank_perp_universe,
    tradable_perp_symbols,
)

_QUOTES = frozenset({"USDT"})


def _info(*entries: dict[str, object]) -> dict[str, object]:
    return {"symbols": list(entries)}


def _perp(
    symbol: str, *, quote: str = "USDT", status: str = "TRADING", contract: str = "PERPETUAL"
) -> dict[str, object]:
    return {"symbol": symbol, "quoteAsset": quote, "status": status, "contractType": contract}


# --- exchangeInfo filtering -------------------------------------------------


@pytest.mark.unit
def test_tradable_keeps_only_live_perpetuals_in_quote() -> None:
    info = _info(
        _perp("BTCUSDT"),
        _perp("ETHUSDT", status="BREAK"),  # halted
        _perp("SOLUSDT", contract="CURRENT_QUARTER"),  # dated delivery
        _perp("ADAUSDC", quote="USDC"),  # wrong quote
        _perp("XRPUSDT"),
        "not-a-dict",  # type: ignore[arg-type]
    )
    assert tradable_perp_symbols(info, quote_assets=_QUOTES) == {"BTCUSDT", "XRPUSDT"}


@pytest.mark.unit
def test_tradable_handles_empty_payload() -> None:
    assert tradable_perp_symbols({}, quote_assets=_QUOTES) == set()


# --- ranking ----------------------------------------------------------------


@pytest.mark.unit
def test_rank_orders_by_quote_volume_desc_and_applies_limit() -> None:
    tickers = [
        {"symbol": "BTCUSDT", "quoteVolume": "100"},
        {"symbol": "XRPUSDT", "quoteVolume": "300"},
        {"symbol": "ETHUSDT", "quoteVolume": "200"},
    ]
    tradable = {"BTCUSDT", "ETHUSDT", "XRPUSDT"}
    assert rank_perp_universe(tickers, tradable=tradable, limit=2) == ["XRP-USDT", "ETH-USDT"]


@pytest.mark.unit
def test_rank_drops_symbols_that_are_not_tradable_perps() -> None:
    tickers = [
        {"symbol": "BTCUSDT", "quoteVolume": "100"},
        {"symbol": "SOLUSDT_250926", "quoteVolume": "999999"},  # dated, not in tradable
    ]
    assert rank_perp_universe(tickers, tradable={"BTCUSDT"}, limit=10) == ["BTC-USDT"]


@pytest.mark.unit
def test_rank_ties_break_deterministically_by_symbol() -> None:
    tickers = [
        {"symbol": "ZZZUSDT", "quoteVolume": "100"},
        {"symbol": "AAAUSDT", "quoteVolume": "100"},
    ]
    tradable = {"AAAUSDT", "ZZZUSDT"}
    assert rank_perp_universe(tickers, tradable=tradable, limit=10) == ["AAA-USDT", "ZZZ-USDT"]


@pytest.mark.unit
def test_rank_applies_min_volume_floor() -> None:
    tickers = [
        {"symbol": "BTCUSDT", "quoteVolume": "100"},
        {"symbol": "ETHUSDT", "quoteVolume": "10"},
    ]
    tradable = {"BTCUSDT", "ETHUSDT"}
    assert rank_perp_universe(tickers, tradable=tradable, limit=10, min_quote_volume=50.0) == ["BTC-USDT"]


@pytest.mark.unit
def test_rank_survives_garbage_entries() -> None:
    tickers = [
        {"symbol": "BTCUSDT", "quoteVolume": "not-a-number"},
        {"symbol": 42, "quoteVolume": "100"},
        "junk",  # type: ignore[list-item]
        {"symbol": "ETHUSDT", "quoteVolume": "100"},
    ]
    tradable = {"BTCUSDT", "ETHUSDT"}
    assert rank_perp_universe(tickers, tradable=tradable, limit=10) == ["ETH-USDT"]


# --- fetch (None vs []) -----------------------------------------------------


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://fapi.binance.com")


@pytest.mark.unit
async def test_fetch_returns_ranked_universe() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/fapi/v1/exchangeInfo":
            return httpx.Response(200, json=_info(_perp("BTCUSDT"), _perp("ETHUSDT")))
        return httpx.Response(
            200,
            json=[
                {"symbol": "BTCUSDT", "quoteVolume": "100"},
                {"symbol": "ETHUSDT", "quoteVolume": "500"},
            ],
        )

    async with _client(handler) as c:
        assert await fetch_perp_universe(c, limit=10) == ["ETH-USDT", "BTC-USDT"]


@pytest.mark.unit
async def test_fetch_returns_none_on_venue_failure() -> None:
    """None means 'keep your existing universe', which [] would not convey."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"msg": "down"})

    async with _client(handler) as c:
        assert await fetch_perp_universe(c, limit=10) is None


@pytest.mark.unit
async def test_fetch_returns_none_on_unexpected_payload_shape() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/fapi/v1/exchangeInfo":
            return httpx.Response(200, json=_info(_perp("BTCUSDT")))
        return httpx.Response(200, json={"unexpected": "object"})

    async with _client(handler) as c:
        assert await fetch_perp_universe(c, limit=10) is None


@pytest.mark.unit
async def test_fetch_returns_empty_list_when_nothing_qualifies() -> None:
    """Distinct from None: the venue answered, the filters just excluded all."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/fapi/v1/exchangeInfo":
            return httpx.Response(200, json=_info(_perp("BTCUSDT", status="BREAK")))
        return httpx.Response(200, json=[{"symbol": "BTCUSDT", "quoteVolume": "100"}])

    async with _client(handler) as c:
        assert await fetch_perp_universe(c, limit=10) == []
