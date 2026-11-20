"""Read API serves materialized snapshots when present, recomputes otherwise.

A sentinel payload (one that recompute could never produce) proves the endpoint
served the snapshot rather than recomputing from the feature store. With an empty
snapshot store, the same endpoints fall back to recomputing — so cold start (no
snapshot yet) never 500s.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.api import create_app
from narrative_svc.models import Observation
from narrative_svc.store import InMemoryFeatureStore
from narrative_svc.store.snapshots import InMemorySnapshotStore

_T = datetime(2026, 6, 18, tzinfo=UTC)
_SENTINEL = "ZZZ_SENTINEL"


def _nobs(metric: str, val: float) -> Observation:
    return Observation(
        source="coingecko",
        entity_type="narrative",
        entity_id="ai",
        metric=metric,
        value=val,
        observed_at=_T,
        ingested_at=_T,
        meta={"name": "AI"},
    )


def _tobs(metric: str, val: float) -> Observation:
    return Observation(
        source="coingecko",
        entity_type="token",
        entity_id="uniswap",
        metric=metric,
        value=val,
        observed_at=_T,
        ingested_at=_T,
        meta={"symbol": "UNI", "name": "Uniswap"},
    )


def _client(store: InMemoryFeatureStore, snaps: InMemorySnapshotStore) -> httpx.AsyncClient:
    app = create_app(store, snaps)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def _store_with_ai() -> InMemoryFeatureStore:
    store = InMemoryFeatureStore()
    await store.append([_nobs("market_cap", 1e9), _tobs("market_cap", 2e9), _tobs("volume_24h", 4e8)])
    return store


# --- snapshot is served (not recomputed) -------------------------------------


@pytest.mark.unit
async def test_narratives_served_from_snapshot() -> None:
    store = await _store_with_ai()
    snaps = InMemorySnapshotStore()
    await snaps.put("radar", _T, {"generated_at": _T.isoformat(), "narratives": [{"id": _SENTINEL}], "by_stage": {}})

    async with _client(store, snaps) as c:
        body = (await c.get("/narratives")).json()

    ids = {n["id"] for n in body["narratives"]}
    assert ids == {_SENTINEL}  # the snapshot, not the recomputed "ai"


@pytest.mark.unit
async def test_narrative_detail_served_from_snapshot() -> None:
    store = await _store_with_ai()
    snaps = InMemorySnapshotStore()
    await snaps.put("radar", _T, {"narratives": [{"id": _SENTINEL, "name": "Z"}]})

    async with _client(store, snaps) as c:
        hit = await c.get(f"/narratives/{_SENTINEL}")
        # "ai" is in the feature store but NOT in the radar snapshot -> 404
        miss = await c.get("/narratives/ai")

    assert hit.status_code == 200 and hit.json()["id"] == _SENTINEL
    assert miss.status_code == 404


@pytest.mark.unit
async def test_opportunities_served_from_snapshot() -> None:
    store = await _store_with_ai()
    snaps = InMemorySnapshotStore()
    await snaps.put(
        "opportunities", _T, {"generated_at": _T.isoformat(), "tokens": [{"id": _SENTINEL}], "by_risk_tier": {}}
    )

    async with _client(store, snaps) as c:
        body = (await c.get("/opportunities")).json()

    assert {t["id"] for t in body["tokens"]} == {_SENTINEL}


@pytest.mark.unit
async def test_portfolios_served_from_snapshot() -> None:
    store = await _store_with_ai()
    snaps = InMemorySnapshotStore()
    await snaps.put("portfolios", _T, {"generated_at": _T.isoformat(), "portfolios": {"sentinel": {}}})

    async with _client(store, snaps) as c:
        body = (await c.get("/portfolios")).json()

    assert set(body["portfolios"]) == {"sentinel"}


@pytest.mark.unit
async def test_narrative_tokens_served_from_snapshot() -> None:
    store = await _store_with_ai()
    snaps = InMemorySnapshotStore()
    sentinel_view = {"generated_at": _T.isoformat(), "tokens": [{"id": _SENTINEL}], "by_risk_tier": {}}
    await snaps.put("narrative_tokens", _T, {"ai": sentinel_view})

    async with _client(store, snaps) as c:
        body = (await c.get("/narratives/ai/tokens")).json()

    assert {t["id"] for t in body["tokens"]} == {_SENTINEL}


# --- fallback to recompute when snapshot absent -------------------------------


@pytest.mark.unit
async def test_falls_back_to_recompute_when_no_snapshot() -> None:
    store = await _store_with_ai()
    snaps = InMemorySnapshotStore()  # empty

    async with _client(store, snaps) as c:
        narratives = (await c.get("/narratives")).json()
        opps = (await c.get("/opportunities")).json()

    assert any(n["id"] == "ai" for n in narratives["narratives"])
    assert any(t["id"] == "uniswap" for t in opps["tokens"])


@pytest.mark.unit
async def test_narrative_tokens_falls_back_for_unmapped_id() -> None:
    store = await _store_with_ai()
    snaps = InMemorySnapshotStore()
    # snapshot exists but only covers "ai"; an un-drilled narrative recomputes (empty)
    await snaps.put("narrative_tokens", _T, {"ai": {"tokens": [], "by_risk_tier": {}}})

    async with _client(store, snaps) as c:
        r = await c.get("/narratives/depin/tokens")

    assert r.status_code == 200
    assert r.json()["tokens"] == []


@pytest.mark.unit
async def test_capital_flows_served_from_snapshot() -> None:
    store = await _store_with_ai()
    snaps = InMemorySnapshotStore()
    await snaps.put(
        "capital_flows",
        _T,
        {
            "generated_at": _T.isoformat(),
            "regime": {"direction": "expanding", "supply": 220e9, "momentum": {}},
            "narratives": [{"id": _SENTINEL}],
            "by_direction": {},
        },
    )

    async with _client(store, snaps) as c:
        body = (await c.get("/capital-flows")).json()

    assert {n["id"] for n in body["narratives"]} == {_SENTINEL}
    assert body["regime"]["direction"] == "expanding"


@pytest.mark.unit
async def test_capital_flows_falls_back_to_recompute() -> None:
    store = await _store_with_ai()
    snaps = InMemorySnapshotStore()  # empty

    async with _client(store, snaps) as c:
        body = (await c.get("/capital-flows")).json()

    assert {"narratives", "regime", "by_direction"} <= set(body)
    assert any(n["id"] == "ai" for n in body["narratives"])
    # macro regime: no macro/stablecoin obs seeded -> neutral, stablecoin leg flat
    assert body["regime"]["risk_state"] == "neutral"
    assert body["regime"]["stablecoin"]["direction"] == "flat"
