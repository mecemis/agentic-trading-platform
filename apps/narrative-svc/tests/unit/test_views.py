"""build_dashboard_views -- materialize the 4 rendered dashboard views from the
point-in-time store, exactly as the read API would otherwise recompute.

These payloads are what the ingest cycle persists to the snapshot store so the
API can serve them directly.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.models import Observation
from narrative_svc.store import InMemoryFeatureStore
from narrative_svc.store.snapshots import InMemorySnapshotStore
from narrative_svc.views import SNAPSHOT_VIEW_KEYS, build_dashboard_views, persist_dashboard_views

_NOW = datetime(2026, 6, 18, tzinfo=UTC)


def _nobs(nid: str, metric: str, val: float) -> Observation:
    return Observation(
        source="coingecko",
        entity_type="narrative",
        entity_id=nid,
        metric=metric,
        value=val,
        observed_at=_NOW,
        ingested_at=_NOW,
        meta={"name": nid.upper()},
    )


def _tobs(tid: str, sym: str, metric: str, val: float) -> Observation:
    return Observation(
        source="coingecko",
        entity_type="token",
        entity_id=tid,
        metric=metric,
        value=val,
        observed_at=_NOW,
        ingested_at=_NOW,
        meta={"symbol": sym, "name": tid},
    )


def _members(nid: str, token_ids: list[str]) -> Observation:
    return Observation(
        source="coingecko",
        entity_type="narrative_members",
        entity_id=nid,
        metric="members",
        value=float(len(token_ids)),
        observed_at=_NOW,
        ingested_at=_NOW,
        meta={"token_ids": token_ids},
    )


async def _seeded_store() -> InMemoryFeatureStore:
    store = InMemoryFeatureStore()
    await store.append(
        [
            _nobs("ai", "market_cap", 1e9),
            _nobs("depin", "market_cap", 5e8),
            *[_tobs(t, s, "market_cap", 2e9) for t, s in [("bitcoin", "BTC"), ("ethereum", "ETH"), ("uniswap", "UNI")]],
            *[_tobs(t, s, "volume_24h", 4e8) for t, s in [("bitcoin", "BTC"), ("ethereum", "ETH"), ("uniswap", "UNI")]],
            _members("ai", ["uniswap"]),
        ]
    )
    return store


@pytest.mark.unit
async def test_returns_all_snapshot_views() -> None:
    views = await build_dashboard_views(await _seeded_store(), _NOW)
    assert set(views) == set(SNAPSHOT_VIEW_KEYS)


@pytest.mark.unit
async def test_radar_and_opportunities_rendered() -> None:
    views = await build_dashboard_views(await _seeded_store(), _NOW)

    radar_ids = {n["id"] for n in views["radar"]["narratives"]}
    opp_ids = {t["id"] for t in views["opportunities"]["tokens"]}

    assert {"ai", "depin"} <= radar_ids
    assert "uniswap" in opp_ids


@pytest.mark.unit
async def test_portfolios_have_three_templates() -> None:
    views = await build_dashboard_views(await _seeded_store(), _NOW)
    assert set(views["portfolios"]["portfolios"]) == {"conservative", "balanced", "aggressive"}


@pytest.mark.unit
async def test_narrative_tokens_keyed_by_narratives_with_members() -> None:
    views = await build_dashboard_views(await _seeded_store(), _NOW)
    nt = views["narrative_tokens"]

    # Only narratives that have recorded membership get an entry.
    assert set(nt) == {"ai"}
    assert any(t["id"] == "uniswap" for t in nt["ai"]["tokens"])
    assert "by_risk_tier" in nt["ai"]


@pytest.mark.unit
async def test_persist_dashboard_views_writes_every_key() -> None:
    snaps = InMemorySnapshotStore()
    views = {k: {"v": k} for k in SNAPSHOT_VIEW_KEYS}

    await persist_dashboard_views(snaps, views, _NOW)

    for k in SNAPSHOT_VIEW_KEYS:
        snap = await snaps.latest(k)
        assert snap is not None
        assert snap.payload == {"v": k}
        assert snap.generated_at == _NOW
