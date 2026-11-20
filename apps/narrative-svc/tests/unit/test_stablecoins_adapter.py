"""Stablecoin supply adapter -- aggregate dry-powder / risk-on-off regime signal.

Free DeFiLlama endpoint ``stablecoins.llama.fi/stablecoincharts/all`` returns a
daily series of total stablecoin circulating USD. We backfill a trailing window
so the regime momentum is computable on day one (narrative-level flow still needs
the point-in-time store to accumulate, but the market regime does not).
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import StablecoinSupplyAdapter

_NOW = datetime(2026, 6, 19, tzinfo=UTC)

# Oldest -> newest, as the live endpoint returns it. Unix-second date strings.
_CHART = [
    {"date": "1700000000", "totalCirculatingUSD": {"peggedUSD": 100.0}},
    {"date": "1700086400", "totalCirculatingUSD": {"peggedUSD": 110.0}},
    {"date": "1700172800", "totalCirculatingUSD": {"peggedUSD": 121.0}},
]


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://stablecoins.llama.fi")


@pytest.mark.unit
async def test_fetch_maps_total_circulating_usd() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path.endswith("/stablecoincharts/all")
        return httpx.Response(200, json=_CHART)

    obs = await StablecoinSupplyAdapter(_client(handler)).fetch(_NOW)

    assert all(o.entity_type == "market" and o.entity_id == "stablecoins" for o in obs)
    assert all(o.metric == "total_circulating_usd" for o in obs)
    assert all(o.source == "stablecoins_llama" for o in obs)
    newest = max(obs, key=lambda o: o.observed_at)
    assert newest.value == 121.0
    # observed_at comes from the point's unix date, ingested_at is "now".
    assert newest.observed_at == datetime(2023, 11, 16, 22, 13, 20, tzinfo=UTC)
    assert newest.ingested_at == _NOW


@pytest.mark.unit
async def test_backfills_only_trailing_window() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_CHART)

    obs = await StablecoinSupplyAdapter(_client(handler), history_days=2).fetch(_NOW)

    # Only the trailing 2 points, oldest first, distinct observed_at.
    values = [o.value for o in sorted(obs, key=lambda o: o.observed_at)]
    assert values == [110.0, 121.0]
    assert len({o.observed_at for o in obs}) == 2


@pytest.mark.unit
async def test_skips_points_missing_value() -> None:
    bad = [{"date": "1700000000", "totalCirculatingUSD": {}}, {"date": "1700086400"}]

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=bad)

    obs = await StablecoinSupplyAdapter(_client(handler)).fetch(_NOW)
    assert obs == []
    assert StablecoinSupplyAdapter(_client(handler)).cost_tier == "free"
