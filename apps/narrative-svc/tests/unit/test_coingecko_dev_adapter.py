"""CoinGecko developer-activity adapter -- a secondary code-quality filter.

CoinGecko's ``/coins/{id}`` carries pre-computed GitHub stats (commits in the last
4 weeks, stars, contributors) — "is this project actually being built?" Free, no
GitHub key. Keyed by CoinGecko id, so it lines up with our token records directly.
Resilient per token; the drill is bounded to the top-N to respect the free rate limit.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import CoinGeckoDevActivityAdapter
from narrative_svc.adapters.coingecko_pacing import CoinGeckoPacer

_NOW = datetime(2026, 6, 21, tzinfo=UTC)
_DEV = {
    "id": "uniswap",
    "symbol": "uni",
    "name": "Uniswap",
    "developer_data": {"commit_count_4_weeks": 12, "stars": 5003, "pull_request_contributors": 42},
}


async def _no_sleep(_seconds: float) -> None:
    return None


def _pacer() -> CoinGeckoPacer:
    """Real pacing logic, no real waiting."""
    return CoinGeckoPacer(sleep=_no_sleep)


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.coingecko.com")


@pytest.mark.unit
async def test_fetch_maps_dev_activity() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert "/coins/uniswap" in req.url.path
        return httpx.Response(200, json=_DEV)

    obs = await CoinGeckoDevActivityAdapter(_client(handler), ["uniswap"], pacer=_pacer()).fetch(_NOW)

    by = {o.metric: o for o in obs}
    assert by["dev_commits_4w"].value == 12.0
    assert by["dev_stars"].value == 5003.0
    assert by["dev_contributors"].value == 42.0
    assert all(o.entity_id == "uniswap" and o.entity_type == "token" for o in obs)
    assert all(o.source == "coingecko" for o in obs)


@pytest.mark.unit
async def test_resilient_per_token() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if "boom" in req.url.path:
            return httpx.Response(500)
        return httpx.Response(200, json=_DEV)

    obs = await CoinGeckoDevActivityAdapter(_client(handler), ["boom", "uniswap"], pacer=_pacer()).fetch(_NOW)

    assert {o.entity_id for o in obs} == {"uniswap"}  # the failed token is skipped, not fatal


@pytest.mark.unit
async def test_skips_null_dev_fields() -> None:
    null_dev = {
        "id": "x",
        "developer_data": {"commit_count_4_weeks": None, "stars": None, "pull_request_contributors": None},
    }

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=null_dev)

    obs = await CoinGeckoDevActivityAdapter(_client(handler), ["x"], pacer=_pacer()).fetch(_NOW)
    assert obs == []
    assert CoinGeckoDevActivityAdapter(_client(handler), [], pacer=_pacer()).cost_tier == "free"
