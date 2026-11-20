"""CoinGecko /global adapter -- crypto-native macro inputs (free, no key).

Total market cap + BTC dominance + total volume as market-level Observations; their
change over time feeds the macro risk-on/off regime.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import CoinGeckoGlobalAdapter

_NOW = datetime(2026, 6, 21, tzinfo=UTC)
_GLOBAL = {
    "data": {
        "total_market_cap": {"usd": 2.28e12, "eth": 1.3e9},
        "market_cap_percentage": {"btc": 56.2, "eth": 9.1},
        "total_volume": {"usd": 49.3e9},
    }
}


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.coingecko.com")


@pytest.mark.unit
async def test_fetch_maps_global_market() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path.endswith("/api/v3/global")
        return httpx.Response(200, json=_GLOBAL)

    obs = await CoinGeckoGlobalAdapter(_client(handler)).fetch(_NOW)

    by = {o.metric: o for o in obs}
    assert by["total_market_cap"].value == 2.28e12
    assert by["btc_dominance"].value == 56.2  # percent, as CoinGecko reports
    assert by["total_volume"].value == 49.3e9
    assert all(o.entity_type == "market" and o.entity_id == "crypto" for o in obs)
    assert all(o.source == "coingecko_global" for o in obs)
    assert all(o.observed_at == _NOW for o in obs)


@pytest.mark.unit
async def test_skips_missing_fields() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {}})

    obs = await CoinGeckoGlobalAdapter(_client(handler)).fetch(_NOW)
    assert obs == []
    assert CoinGeckoGlobalAdapter(_client(handler)).cost_tier == "free"
