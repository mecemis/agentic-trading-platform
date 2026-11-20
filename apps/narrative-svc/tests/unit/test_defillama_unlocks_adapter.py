"""DeFiLlama unlocks adapter -- forward-dated token unlock timing (free CDN).

`defillama-datasets.llama.fi/emissions/{slug}` (the data DeFiLlama's own unlocks page
loads; the documented /api/emissions is paywalled, this CDN is not) carries per-category
vesting curves. We derive the next future unlock step + the next-30-day unlock total so
the scorer can finally feed the (already-calibrated) UnlockEvent acute-risk hook.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import DeFiLlamaUnlocksAdapter
from narrative_svc.adapters.defillama_unlocks import _next_unlock

_NOW = datetime(2026, 6, 22, tzinfo=UTC)
_NOW_TS = int(_NOW.timestamp())
_DAY = 86400

# Investors: +500 in 5d, +1500 in 40d (outside 30d). Team: +200 in 5d. Airdrop: past only.
_DOCUMENTED = {
    "data": [
        {
            "label": "Investors",
            "data": [
                {"timestamp": _NOW_TS - _DAY, "unlocked": 1000},
                {"timestamp": _NOW_TS + 5 * _DAY, "unlocked": 1500},
                {"timestamp": _NOW_TS + 40 * _DAY, "unlocked": 3000},
            ],
        },
        {
            "label": "Team",
            "data": [
                {"timestamp": _NOW_TS - _DAY, "unlocked": 2000},
                {"timestamp": _NOW_TS + 5 * _DAY, "unlocked": 2200},
            ],
        },
        {
            "label": "Airdrop",
            "data": [
                {"timestamp": _NOW_TS - 10 * _DAY, "unlocked": 500},
                {"timestamp": _NOW_TS - _DAY, "unlocked": 800},
            ],
        },
    ]
}


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://defillama-datasets.llama.fi")


@pytest.mark.unit
def test_next_unlock_derives_soonest_step_and_30d_total() -> None:
    next_ts, window_tokens, top = _next_unlock(_DOCUMENTED, _NOW, window_days=30)

    assert next_ts == _NOW_TS + 5 * _DAY  # soonest future step across categories
    assert window_tokens == 700.0  # 500 (Investors 5d) + 200 (Team 5d); the 40d step is excluded
    assert top[0] == ("Investors", 500.0)  # largest in-window unlock first


@pytest.mark.unit
async def test_fetch_emits_next_ts_and_window_tokens() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/emissions/ethena"
        return httpx.Response(200, json={"documentedData": _DOCUMENTED})

    adapter = DeFiLlamaUnlocksAdapter(_client(handler), {"ethena": "ethena"}, [("ethena", "ENA")])
    obs = await adapter.fetch(_NOW)

    by_metric = {o.metric: o for o in obs}
    assert by_metric["unlock_next_ts"].value == float(_NOW_TS + 5 * _DAY)
    assert by_metric["unlock_30d_tokens"].value == 700.0
    assert all(o.entity_type == "token" and o.entity_id == "ethena" for o in obs)


@pytest.mark.unit
async def test_unmapped_token_skipped_and_failure_survived() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if "bad" in req.url.path:
            return httpx.Response(404)
        return httpx.Response(200, json={"documentedData": _DOCUMENTED})

    adapter = DeFiLlamaUnlocksAdapter(
        _client(handler), {"ena": "ethena", "bad": "bad"}, [("ghost", "X"), ("bad", "B"), ("ena", "E")]
    )
    obs = await adapter.fetch(_NOW)

    assert {o.entity_id for o in obs} == {"ena"}  # ghost unmapped, bad 404 failed soft


@pytest.mark.unit
async def test_no_future_unlocks_emits_nothing() -> None:
    past_only = {"data": [{"label": "X", "data": [{"timestamp": _NOW_TS - _DAY, "unlocked": 100}]}]}

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"documentedData": past_only})

    obs = await DeFiLlamaUnlocksAdapter(_client(handler), {"t": "t"}, [("t", "T")]).fetch(_NOW)

    assert obs == []  # fully unlocked -> no acute event
