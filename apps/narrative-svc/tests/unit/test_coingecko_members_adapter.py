"""CoinGecko category-members adapter -- token↔narrative membership ingestion."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import CoinGeckoCategoryMembersAdapter
from narrative_svc.adapters.coingecko_pacing import CoinGeckoPacer

_NOW = datetime(2026, 6, 17, tzinfo=UTC)
_MEMBERS = {
    "artificial-intelligence": [
        {
            "id": "render-token",
            "symbol": "rndr",
            "name": "Render",
            "current_price": 5.0,
            "market_cap": 2e9,
            "total_volume": 3e8,
            "price_change_percentage_24h": 4.0,
            "market_cap_rank": 40,
        },
        {
            "id": "fetch-ai",
            "symbol": "fet",
            "name": "Fetch.ai",
            "current_price": 1.0,
            "market_cap": 1e9,
            "total_volume": 2e8,
            "price_change_percentage_24h": 6.0,
            "market_cap_rank": 60,
        },
    ],
}


async def _no_sleep(_seconds: float) -> None:
    return None


def _pacer() -> CoinGeckoPacer:
    """Real pacing logic, no real waiting."""
    return CoinGeckoPacer(sleep=_no_sleep)


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.coingecko.com")


@pytest.mark.unit
async def test_fetch_emits_token_and_membership_observations() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert "/coins/markets" in req.url.path
        cat = req.url.params.get("category")
        return httpx.Response(200, json=_MEMBERS.get(cat, []))

    obs = await CoinGeckoCategoryMembersAdapter(_client(handler), ["artificial-intelligence"], pacer=_pacer()).fetch(
        _NOW
    )

    # member tokens ingested as token observations (so they can be scored)
    assert [o for o in obs if o.entity_type == "token" and o.entity_id == "render-token" and o.metric == "market_cap"]
    # one membership observation per narrative, token ids in meta
    mem = [o for o in obs if o.entity_type == "narrative_members" and o.entity_id == "artificial-intelligence"]
    assert len(mem) == 1
    assert mem[0].metric == "members"
    assert mem[0].value == 2.0
    assert set(mem[0].meta["token_ids"]) == {"render-token", "fetch-ai"}


@pytest.mark.unit
async def test_identity_and_empty_category() -> None:
    adapter = CoinGeckoCategoryMembersAdapter(
        _client(lambda r: httpx.Response(200, json=[])), ["depin"], pacer=_pacer()
    )
    assert adapter.name == "coingecko"
    assert adapter.cost_tier == "free"

    obs = await adapter.fetch(_NOW)

    # still records an (empty) membership snapshot for the narrative
    mem = [o for o in obs if o.entity_type == "narrative_members" and o.entity_id == "depin"]
    assert len(mem) == 1
    assert mem[0].value == 0.0
    assert mem[0].meta["token_ids"] == []


@pytest.mark.unit
async def test_fetch_is_resilient_per_category() -> None:
    # one category erroring (e.g. a 429/500) must NOT sink the others.
    def handler(req: httpx.Request) -> httpx.Response:
        cat = req.url.params.get("category")
        if cat == "broken":
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json=_MEMBERS.get(cat, []))

    obs = await CoinGeckoCategoryMembersAdapter(
        _client(handler), ["broken", "artificial-intelligence"], pacer=_pacer()
    ).fetch(_NOW)

    # the good category still produced its membership + token observations
    assert [o for o in obs if o.entity_type == "narrative_members" and o.entity_id == "artificial-intelligence"]
    assert [o for o in obs if o.entity_type == "token" and o.entity_id == "render-token"]
    # the broken category was skipped (no membership row claiming it's empty)
    assert not [o for o in obs if o.entity_type == "narrative_members" and o.entity_id == "broken"]
