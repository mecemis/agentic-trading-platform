"""SoSoValue fundraising adapter -- per-token VC-backing enrichment.

`GET /currencies/{currency_id}/fundraising` returns a `{code,data}` envelope whose
`data.fundraising_rounds[]` carries (verified 2026-06-22, docs were wrong about field
names) `timestamp` (ms string), `amount` (bare millions) / `amount_display` ("$188M"),
`valuation` (locale-noisy, ignored), and `investors[]` {name, is_lead_investor}. The
adapter reduces a token's rounds to `vc_total_raised` / `vc_round_count` /
`vc_latest_round_ms`, with lead investors + latest round stashed in meta.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import SoSoValueFundraisingAdapter

_NOW = datetime(2026, 6, 22, tzinfo=UTC)

_ENA_ROUNDS = [
    {"round": "Strategic", "amount": None, "amount_display": None, "timestamp": "1749427200000", "investors": []},
    {
        "round": "Strategic",
        "amount": "100",
        "amount_display": "$100M",
        "timestamp": "1740355200000",
        "investors": [{"name": "Franklin Templeton", "is_lead_investor": True}],
    },
    {
        "round": "Seed Plus",
        "amount": "14",
        "amount_display": "$14M",
        "timestamp": "1707000000000",
        "investors": [
            {"name": "Dragonfly", "is_lead_investor": True},
            {"name": "BH Digital", "is_lead_investor": False},
        ],
    },
]


def _envelope(rounds: list[dict[str, object]]) -> dict[str, object]:
    return {"code": 0, "message": "success", "data": {"fundraising_rounds": rounds}, "details": None}


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://openapi.sosovalue.com")


@pytest.mark.unit
async def test_enriches_token_with_reduced_fundraising_metrics() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/openapi/v1/currencies/CID-ENA/fundraising"
        return httpx.Response(200, json=_envelope(_ENA_ROUNDS))

    adapter = SoSoValueFundraisingAdapter(_client(handler), {"ENA": "CID-ENA"}, [("ethena", "ENA")])
    obs = await adapter.fetch(_NOW)

    by_metric = {o.metric: o for o in obs}
    assert all(o.entity_type == "token" and o.entity_id == "ethena" and o.source == "sosovalue" for o in obs)
    assert by_metric["vc_total_raised"].value == 114_000_000.0  # 100M + 14M (None-amount round counts but adds 0)
    assert by_metric["vc_round_count"].value == 3.0
    assert by_metric["vc_latest_round_ms"].value == 1_749_427_200_000.0  # max timestamp
    assert by_metric["vc_round_count"].meta["lead_investors"] == ["Franklin Templeton", "Dragonfly"]


@pytest.mark.unit
async def test_parses_amount_display_units() -> None:
    rounds = [
        {"amount_display": "$2.5B", "timestamp": "1700000000000", "investors": []},
        {"amount": "188", "amount_display": None, "timestamp": "1690000000000", "investors": []},  # bare = millions
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_envelope(rounds))

    obs = await SoSoValueFundraisingAdapter(_client(handler), {"X": "CID-X"}, [("x", "X")]).fetch(_NOW)

    total = next(o for o in obs if o.metric == "vc_total_raised")
    assert total.value == 2_688_000_000.0  # 2.5e9 + 188e6


@pytest.mark.unit
async def test_skips_tokens_without_currency_match() -> None:
    def handler(req: httpx.Request) -> httpx.Response:  # pragma: no cover - must not be called
        raise AssertionError("should not fetch for an unmapped symbol")

    obs = await SoSoValueFundraisingAdapter(_client(handler), {"ENA": "CID-ENA"}, [("ghost", "GHOST")]).fetch(_NOW)

    assert obs == []


@pytest.mark.unit
async def test_paces_calls_to_respect_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr("narrative_svc.adapters.sosovalue_fundraising.asyncio.sleep", fake_sleep)

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_envelope(_ENA_ROUNDS))

    adapter = SoSoValueFundraisingAdapter(
        _client(handler), {"A": "CID-A", "B": "CID-B"}, [("a", "A"), ("b", "B")], request_interval=3.5
    )
    await adapter.fetch(_NOW)

    assert sleeps == [3.5]  # paced once between the two calls (n-1 sleeps), not before the first


@pytest.mark.unit
async def test_retries_on_429_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr("narrative_svc.adapters.sosovalue_fundraising.asyncio.sleep", fake_sleep)
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"message": "rate limited"})
        return httpx.Response(200, json=_envelope(_ENA_ROUNDS))

    adapter = SoSoValueFundraisingAdapter(_client(handler), {"ENA": "CID-ENA"}, [("ethena", "ENA")], retry_backoff=0.0)
    obs = await adapter.fetch(_NOW)

    assert calls["n"] == 2  # 429 once, retried, then 200
    assert {o.entity_id for o in obs} == {"ethena"}


@pytest.mark.unit
async def test_one_failing_token_does_not_sink_the_rest() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/CID-BAD/fundraising"):
            return httpx.Response(500, json={"code": 1, "message": "boom"})
        return httpx.Response(200, json=_envelope(_ENA_ROUNDS))

    adapter = SoSoValueFundraisingAdapter(
        _client(handler), {"BAD": "CID-BAD", "ENA": "CID-ENA"}, [("bad", "BAD"), ("ethena", "ENA")]
    )
    obs = await adapter.fetch(_NOW)

    assert {o.entity_id for o in obs} == {"ethena"}  # bad failed soft, ena survived
