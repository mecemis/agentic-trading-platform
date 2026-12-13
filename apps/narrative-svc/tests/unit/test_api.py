"""FastAPI read API -- narratives radar, token opportunities, detail endpoints.

Exercised in-process via httpx ASGITransport against an in-memory store, so no
network or DB is needed.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.api import create_app
from narrative_svc.models import Observation
from narrative_svc.store import InMemoryFeatureStore

_PAST = datetime(2026, 5, 1, tzinfo=UTC)


def _nobs(metric: str, val: float) -> Observation:
    return Observation(
        source="coingecko",
        entity_type="narrative",
        entity_id="ai",
        metric=metric,
        value=val,
        observed_at=_PAST,
        ingested_at=_PAST,
        meta={"name": "AI"},
    )


def _tobs(metric: str, val: float) -> Observation:
    return Observation(
        source="coingecko",
        entity_type="token",
        entity_id="uniswap",
        metric=metric,
        value=val,
        observed_at=_PAST,
        ingested_at=_PAST,
        meta={"symbol": "UNI", "name": "Uniswap"},
    )


def _client(store: InMemoryFeatureStore) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(store)), base_url="http://t")


@pytest.mark.unit
async def test_health() -> None:
    async with _client(InMemoryFeatureStore()) as c:
        r = await c.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


@pytest.mark.unit
async def test_health_reports_the_shared_liveness_contract() -> None:
    """The Service Health page reads version and uptime (started_at) from every service."""
    async with _client(InMemoryFeatureStore()) as c:
        body = (await c.get("/health")).json()
    assert body["service"] == "narrative-svc"
    assert body["version"] == "0.1.0"
    datetime.fromisoformat(body["started_at"])
    datetime.fromisoformat(body["timestamp"])


@pytest.mark.unit
async def test_ready_answers_like_every_other_service() -> None:
    async with _client(InMemoryFeatureStore()) as c:
        r = await c.get("/ready")
    assert r.status_code == 200
    assert r.json()["service"] == "narrative-svc"


@pytest.mark.unit
async def test_narratives_endpoint() -> None:
    store = InMemoryFeatureStore()
    await store.append([_nobs("market_cap", 1e9), _nobs("market_cap_change_24h", 5.0)])
    async with _client(store) as c:
        r = await c.get("/narratives")
    assert r.status_code == 200
    body = r.json()
    assert any(n["id"] == "ai" for n in body["narratives"])
    assert "by_stage" in body


@pytest.mark.unit
async def test_narrative_detail_and_404() -> None:
    store = InMemoryFeatureStore()
    await store.append([_nobs("market_cap", 1e9)])
    async with _client(store) as c:
        ok = await c.get("/narratives/ai")
        missing = await c.get("/narratives/nope")
    assert ok.status_code == 200
    assert ok.json()["id"] == "ai"
    assert missing.status_code == 404


@pytest.mark.unit
async def test_opportunities_endpoint() -> None:
    store = InMemoryFeatureStore()
    await store.append([_tobs("market_cap", 2e9), _tobs("volume_24h", 4e8), _tobs("price_change_24h", 0.05)])
    async with _client(store) as c:
        r = await c.get("/opportunities")
    assert r.status_code == 200
    body = r.json()
    assert any(t["id"] == "uniswap" for t in body["tokens"])
    assert "by_risk_tier" in body


@pytest.mark.unit
async def test_token_detail_and_404() -> None:
    store = InMemoryFeatureStore()
    await store.append([_tobs("market_cap", 2e9), _tobs("volume_24h", 4e8)])
    async with _client(store) as c:
        ok = await c.get("/tokens/uniswap")
        missing = await c.get("/tokens/nope")
    assert ok.status_code == 200
    assert ok.json()["id"] == "uniswap"
    assert missing.status_code == 404


def _members(narrative_id: str, token_ids: list[str]) -> Observation:
    return Observation(
        source="coingecko",
        entity_type="narrative_members",
        entity_id=narrative_id,
        metric="members",
        value=float(len(token_ids)),
        observed_at=_PAST,
        ingested_at=_PAST,
        meta={"token_ids": token_ids},
    )


@pytest.mark.unit
async def test_narrative_tokens_endpoint() -> None:
    store = InMemoryFeatureStore()
    await store.append([_tobs("market_cap", 2e9), _tobs("volume_24h", 4e8), _members("ai", ["uniswap"])])
    async with _client(store) as c:
        r = await c.get("/narratives/ai/tokens")
        empty = await c.get("/narratives/nobody/tokens")
    assert r.status_code == 200
    assert any(t["id"] == "uniswap" for t in r.json()["tokens"])
    assert "by_risk_tier" in r.json()
    # a narrative with no recorded membership -> 200 with empty tokens (not 404)
    assert empty.status_code == 200
    assert empty.json()["tokens"] == []


def _tok(tid: str, symbol: str, metric: str, val: float) -> Observation:
    return Observation(
        source="coingecko",
        entity_type="token",
        entity_id=tid,
        metric=metric,
        value=val,
        observed_at=_PAST,
        ingested_at=_PAST,
        meta={"symbol": symbol, "name": tid},
    )


@pytest.mark.unit
async def test_portfolios_endpoint() -> None:
    store = InMemoryFeatureStore()
    for tid, sym in [("bitcoin", "BTC"), ("ethereum", "ETH"), ("uniswap", "UNI")]:
        await store.append([_tok(tid, sym, "market_cap", 2e9), _tok(tid, sym, "volume_24h", 4e8)])
    async with _client(store) as c:
        r = await c.get("/portfolios")
    assert r.status_code == 200
    body = r.json()
    assert set(body["portfolios"]) == {"conservative", "balanced", "aggressive"}
    core_ids = {p["token_id"] for p in body["portfolios"]["conservative"]["positions"] if p["kind"] == "core"}
    assert core_ids == {"bitcoin", "ethereum"}
