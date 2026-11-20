"""InMemorySnapshotStore -- latest-wins materialized dashboard snapshots.

The snapshot store holds the per-view rendered payloads the daily ingest cycle
produces, so the read API serves the latest snapshot instead of recomputing.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.store.snapshots import InMemorySnapshotStore

_T1 = datetime(2026, 6, 17, tzinfo=UTC)
_T2 = datetime(2026, 6, 18, tzinfo=UTC)


@pytest.mark.unit
async def test_latest_returns_none_when_absent() -> None:
    store = InMemorySnapshotStore()
    assert await store.latest("radar") is None


@pytest.mark.unit
async def test_put_then_latest_round_trips() -> None:
    store = InMemorySnapshotStore()
    payload = {"generated_at": _T1.isoformat(), "narratives": [{"id": "ai"}]}

    await store.put("radar", _T1, payload)
    snap = await store.latest("radar")

    assert snap is not None
    assert snap.view_key == "radar"
    assert snap.generated_at == _T1
    assert snap.payload == payload


@pytest.mark.unit
async def test_latest_supersedes_older_generated_at() -> None:
    store = InMemorySnapshotStore()
    await store.put("radar", _T1, {"day": 1})
    await store.put("radar", _T2, {"day": 2})

    snap = await store.latest("radar")

    assert snap is not None
    assert snap.generated_at == _T2
    assert snap.payload == {"day": 2}


@pytest.mark.unit
async def test_view_keys_are_independent() -> None:
    store = InMemorySnapshotStore()
    await store.put("radar", _T1, {"v": "radar"})
    await store.put("opportunities", _T1, {"v": "opps"})

    radar = await store.latest("radar")
    opps = await store.latest("opportunities")

    assert radar is not None and radar.payload == {"v": "radar"}
    assert opps is not None and opps.payload == {"v": "opps"}
