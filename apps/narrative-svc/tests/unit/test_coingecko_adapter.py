"""CoinGecko adapter -- maps free category data to narrative Observations."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import CoinGeckoAdapter

_NOW = datetime(2026, 6, 17, tzinfo=UTC)
_CATEGORIES = [
    {
        "id": "artificial-intelligence",
        "name": "Artificial Intelligence",
        "market_cap": 1000.0,
        "volume_24h": 50.0,
        "market_cap_change_24h": 7.5,
        "top_3_coins": ["a", "b", "c"],
    },
    {
        "id": "depin",
        "name": "DePIN",
        "market_cap": None,  # null must be skipped, not coerced to 0
        "volume_24h": 10.0,
        "market_cap_change_24h": -2.0,
        "top_3_coins": [],
    },
]


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.coingecko.com")


@pytest.mark.unit
async def test_fetch_maps_categories_to_narrative_observations() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert "/coins/categories" in req.url.path
        return httpx.Response(200, json=_CATEGORIES)

    obs = await CoinGeckoAdapter(_client(handler)).fetch(_NOW)

    ai_mcap = [o for o in obs if o.entity_id == "artificial-intelligence" and o.metric == "market_cap"]
    assert len(ai_mcap) == 1
    assert ai_mcap[0].value == 1000.0
    assert ai_mcap[0].entity_type == "narrative"
    assert ai_mcap[0].source == "coingecko"
    assert ai_mcap[0].observed_at == _NOW
    assert ai_mcap[0].meta["name"] == "Artificial Intelligence"


@pytest.mark.unit
async def test_fetch_skips_null_metrics() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_CATEGORIES)

    obs = await CoinGeckoAdapter(_client(handler)).fetch(_NOW)

    assert not [o for o in obs if o.entity_id == "depin" and o.metric == "market_cap"]
    assert [o for o in obs if o.entity_id == "depin" and o.metric == "volume_24h"]


@pytest.mark.unit
async def test_adapter_identity_is_free_tier() -> None:
    adapter = CoinGeckoAdapter(_client(lambda req: httpx.Response(200, json=[])))
    assert adapter.name == "coingecko"
    assert adapter.cost_tier == "free"
    assert await adapter.fetch(_NOW) == []
