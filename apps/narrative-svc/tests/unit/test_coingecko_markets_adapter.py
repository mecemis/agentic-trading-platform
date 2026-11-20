"""CoinGecko markets adapter -- maps free /coins/markets to token Observations."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import CoinGeckoMarketsAdapter

_NOW = datetime(2026, 6, 17, tzinfo=UTC)
_MARKETS = [
    {
        "id": "bitcoin",
        "symbol": "btc",
        "name": "Bitcoin",
        "current_price": 60000.0,
        "market_cap": 1.2e12,
        "fully_diluted_valuation": 1.26e12,
        "total_volume": 3e10,
        "price_change_percentage_24h": 2.5,
        "circulating_supply": 19.5e6,
        "total_supply": 21e6,
        "market_cap_rank": 1,
    },
    {
        "id": "weirdcoin",
        "symbol": "wc",
        "name": "Weird",
        "current_price": 1.0,
        "market_cap": None,
        "fully_diluted_valuation": None,
        "total_volume": 1000.0,
        "price_change_percentage_24h": None,
        "circulating_supply": None,
        "total_supply": None,
        "market_cap_rank": None,
    },
]


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.coingecko.com")


@pytest.mark.unit
async def test_fetch_maps_markets_to_token_observations() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert "/coins/markets" in req.url.path
        return httpx.Response(200, json=_MARKETS)

    obs = await CoinGeckoMarketsAdapter(_client(handler)).fetch(_NOW)

    price = [o for o in obs if o.entity_id == "bitcoin" and o.metric == "price"]
    assert len(price) == 1
    assert price[0].value == 60000.0
    assert price[0].entity_type == "token"
    assert price[0].meta["symbol"] == "BTC"
    # FDV mapped through
    assert [o for o in obs if o.entity_id == "bitcoin" and o.metric == "fdv"][0].value == 1.26e12
    # percentage normalised to a fraction
    pc = [o for o in obs if o.entity_id == "bitcoin" and o.metric == "price_change_24h"]
    assert pc[0].value == pytest.approx(0.025)


@pytest.mark.unit
async def test_fetch_skips_null_metrics() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_MARKETS)

    obs = await CoinGeckoMarketsAdapter(_client(handler)).fetch(_NOW)

    assert not [o for o in obs if o.entity_id == "weirdcoin" and o.metric == "market_cap"]
    assert not [o for o in obs if o.entity_id == "weirdcoin" and o.metric == "price_change_24h"]
    assert [o for o in obs if o.entity_id == "weirdcoin" and o.metric == "volume_24h"]


@pytest.mark.unit
async def test_identity_free_tier() -> None:
    adapter = CoinGeckoMarketsAdapter(_client(lambda r: httpx.Response(200, json=[])))
    assert adapter.name == "coingecko"
    assert adapter.cost_tier == "free"
    assert await adapter.fetch(_NOW) == []
