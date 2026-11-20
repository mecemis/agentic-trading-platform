"""DeFiLlama adapter -- maps free protocol data to TVL Observations."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import DeFiLlamaAdapter

_NOW = datetime(2026, 6, 17, tzinfo=UTC)
_PROTOCOLS = [
    {
        "name": "Aave",
        "slug": "aave",
        "tvl": 1000.0,
        "category": "Lending",
        "chains": ["Ethereum"],
        "change_1d": 1.2,
        "gecko_id": "aave",
    },
    {"name": "Bad", "slug": "bad", "tvl": None, "category": "X", "chains": []},
]


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.llama.fi")


@pytest.mark.unit
async def test_fetch_maps_protocol_tvl() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path.endswith("/protocols")
        return httpx.Response(200, json=_PROTOCOLS)

    obs = await DeFiLlamaAdapter(_client(handler)).fetch(_NOW)

    tvl = [o for o in obs if o.entity_id == "aave" and o.metric == "tvl"]
    assert len(tvl) == 1
    assert tvl[0].value == 1000.0
    assert tvl[0].entity_type == "protocol"
    assert tvl[0].source == "defillama"
    assert tvl[0].meta["category"] == "Lending"
    assert tvl[0].meta["gecko_id"] == "aave"  # joins protocol -> token membership


@pytest.mark.unit
async def test_fetch_skips_null_tvl() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_PROTOCOLS)

    obs = await DeFiLlamaAdapter(_client(handler)).fetch(_NOW)

    assert not [o for o in obs if o.entity_id == "bad"]
    assert DeFiLlamaAdapter(_client(lambda r: httpx.Response(200, json=[]))).cost_tier == "free"
