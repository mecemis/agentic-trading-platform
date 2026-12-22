"""The runner's reads of the registry, market-data and portfolio-state, and its call to the risk gate."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from strategy_runner_svc.clients import Downstreams, UpstreamError

from platform_risk.contracts import RiskRequest

pytestmark = pytest.mark.unit

URLS = {
    "registry": "http://registry",
    "market_data": "http://market",
    "portfolio": "http://portfolio",
    "risk": "http://risk",
}


def _client(handler: httpx.MockTransport) -> Downstreams:
    http = httpx.AsyncClient(transport=handler)
    return Downstreams(
        http,
        registry_url=URLS["registry"],
        market_data_url=URLS["market_data"],
        portfolio_url=URLS["portfolio"],
        risk_url=URLS["risk"],
    )


async def test_approved_strategies_reads_every_page_of_the_approved_stage() -> None:
    seen: list[httpx.URL] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        page = int(request.url.params["page"])
        items = [{"strategy_id": f"s{page}"}] if page <= 2 else []
        return httpx.Response(200, json={"items": items, "total": 2, "page": page, "limit": 1})

    strategies = await _client(httpx.MockTransport(handle)).approved_strategies()

    assert [s["strategy_id"] for s in strategies] == ["s1", "s2"]
    assert all(u.params["stage"] == "approved" for u in seen)


async def test_closed_bars_parses_the_candle_page_oldest_first() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/candles"
        assert request.url.params["symbol"] == "BTC-USDT"
        assert (request.url.params["interval"], request.url.params["limit"]) == ("1h", "500")
        candles = [
            {"t": 1797897600, "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5, "v": 10.0},
            {"t": 1797901200, "o": 1.5, "h": 2.5, "l": 1.0, "c": 2.0, "v": 11.0},
        ]
        return httpx.Response(200, json={"candles": candles})

    bars = await _client(httpx.MockTransport(handle)).closed_bars("BTC-USDT", "1h", 500)

    assert [b.close for b in bars] == [1.5, 2.0]
    assert bars[0].open_time == datetime.fromtimestamp(1797897600, tz=UTC)


async def test_position_of_is_the_strategys_open_paper_position() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.params["strategy_id"] == "s-v1"
        assert request.url.params["environment"] == "paper"
        return httpx.Response(
            200,
            json=[
                {"symbol": "BTC-USDT", "side": "flat", "quantity": "0"},
                {"symbol": "BTC-USDT", "side": "short", "quantity": "0.5"},
            ],
        )

    position = await _client(httpx.MockTransport(handle)).position_of("s-v1", "BTC-USDT")
    assert position is not None and (position.side, position.quantity) == ("short", 0.5)


async def test_no_open_position_is_none() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=[]))
    assert await _client(transport).position_of("s-v1", "BTC-USDT") is None


async def test_paper_equity() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"total_equity": "100000.00"}))
    assert await _client(transport).paper_equity() == 100_000.0


async def test_evaluate_posts_the_request_and_parses_the_verdict() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/risk/evaluate"
        body = json.loads(request.content)
        assert (body["symbol"], body["direction"]) == ("BTC-USDT", "long")
        return httpx.Response(200, json={"verdict": "approved", "checks_passed": [], "checks_failed": []})

    request = RiskRequest(
        symbol="BTC-USDT",
        direction="long",
        strategy_id="s-v1",
        strategy_version="1.0.0",
        quantity=Decimal("0.1"),
        notional_value=Decimal("4500"),
        environment="paper",
        trace_id="t-1",
    )
    response = await _client(httpx.MockTransport(handle)).evaluate(request)
    assert response.verdict == "approved"


async def test_a_failed_upstream_names_the_service() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(503, text="down"))
    with pytest.raises(UpstreamError, match="market-data"):
        await _client(transport).closed_bars("BTC-USDT", "1h", 500)


async def test_strategy_reads_one_strategy_and_a_missing_one_is_none() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/strategies/known-v1":
            return httpx.Response(200, json={"strategy_id": "known-v1", "current_stage": "retired"})
        return httpx.Response(404, json={"detail": "not found"})

    client = _client(httpx.MockTransport(handle))
    found = await client.strategy("known-v1")
    assert found is not None and found["current_stage"] == "retired"
    assert await client.strategy("gone-v1") is None
