"""SoSoValue allocation adapter -- per-token insider-overhang enrichment.

`GET /currencies/{currency_id}/token-economics` returns `token_allocation[]`
({holder, percentage}). We classify each holder as insider (team / investors /
core contributors / strategic …) vs not (community / ecosystem / foundation /
treasury / airdrop / staking / launch) and sum the insider share -> how much of the
supply sits with parties that eventually unlock and sell. Complements FDV/MC (which
says *how much* is locked, not *who holds it*).
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import SoSoValueAllocationAdapter
from narrative_svc.adapters.sosovalue_allocation import _is_insider

_NOW = datetime(2026, 6, 22, tzinfo=UTC)

# ARB: insider = Team & Advisors (26.94) + Investors (17.53) = 44.47
_ARB_ALLOC = [
    {"holder": "DAO Treasury", "percentage": 35.28},
    {"holder": "Team & Advisors", "percentage": 26.94},
    {"holder": "Investors", "percentage": 17.53},
    {"holder": "Airdrop", "percentage": 11.62},
    {"holder": "Arbitrum Foundation", "percentage": 7.5},
]


def _envelope(alloc: list[dict[str, object]]) -> dict[str, object]:
    return {"code": 0, "message": "success", "data": {"token_allocation": alloc}, "details": None}


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://openapi.sosovalue.com")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("holder", "insider"),
    [
        ("Team & Advisors", True),
        ("Investors", True),
        ("Core Contributors", True),
        ("Strategic Network Participants", True),
        ("Seed", True),
        ("DAO Treasury", False),
        ("Community", False),
        ("Ecosystem Development", False),
        ("Airdrop", False),
        ("Foundation", False),
        ("Staking Rewards", False),
        ("Binance Launchpool", False),
        ("Community Advisors", False),  # exclude keyword wins over insider keyword
    ],
)
def test_insider_classification(holder: str, insider: bool) -> None:
    assert _is_insider(holder) is insider


@pytest.mark.unit
async def test_computes_insider_allocation_pct() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/openapi/v1/currencies/CID-ARB/token-economics"
        return httpx.Response(200, json=_envelope(_ARB_ALLOC))

    adapter = SoSoValueAllocationAdapter(_client(handler), {"ARB": "CID-ARB"}, [("arbitrum", "ARB")])
    obs = await adapter.fetch(_NOW)

    by_metric = {o.metric: o for o in obs}
    assert by_metric["insider_allocation_pct"].entity_id == "arbitrum"
    assert by_metric["insider_allocation_pct"].value == pytest.approx(44.47)
    assert by_metric["insider_allocation_pct"].meta["top_holders"][0] == ["DAO Treasury", 35.28]


@pytest.mark.unit
async def test_skips_unmapped_and_survives_failure() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if "CID-BAD" in req.url.path:
            return httpx.Response(500, json={"code": 1, "message": "boom"})
        return httpx.Response(200, json=_envelope(_ARB_ALLOC))

    adapter = SoSoValueAllocationAdapter(
        _client(handler),
        {"ARB": "CID-ARB", "BAD": "CID-BAD"},
        [("ghost", "GHOST"), ("bad", "BAD"), ("arbitrum", "ARB")],
    )
    obs = await adapter.fetch(_NOW)

    assert {o.entity_id for o in obs} == {"arbitrum"}  # GHOST unmapped, BAD failed soft
