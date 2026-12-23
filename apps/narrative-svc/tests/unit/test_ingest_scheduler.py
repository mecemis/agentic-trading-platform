"""The ingest scheduler: runs the collection cycle when the last one is due, and
says what it is doing, so the dashboard can explain an empty page."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from narrative_svc.api import create_app
from narrative_svc.scheduler import IngestScheduler, ingest_settings_from_env
from narrative_svc.store import InMemoryFeatureStore
from narrative_svc.store.snapshots import InMemorySnapshotStore

_NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
_DAY = timedelta(hours=24)


class _Cycle:
    """A stand-in for the real collection cycle: writes a radar snapshot, or fails."""

    def __init__(self, snapshots: InMemorySnapshotStore, *, fail: bool = False) -> None:
        self.snapshots = snapshots
        self.fail = fail
        self.calls = 0

    async def __call__(self) -> None:
        self.calls += 1
        if self.fail:
            raise RuntimeError("coingecko unreachable")
        await self.snapshots.put("radar", _NOW, {"narratives": []})


def _scheduler(snapshots: InMemorySnapshotStore, cycle: _Cycle, *, now: datetime = _NOW) -> IngestScheduler:
    return IngestScheduler(snapshots, cycle, interval=_DAY, now=lambda: now)


def test_settings_default_to_on_once_a_day() -> None:
    settings = ingest_settings_from_env({})
    assert settings.enabled is True
    assert settings.interval == _DAY


def test_settings_read_the_switch_and_the_interval() -> None:
    settings = ingest_settings_from_env({"NARRATIVE_INGEST_ENABLED": "false", "NARRATIVE_INGEST_INTERVAL_HOURS": "6"})
    assert settings.enabled is False
    assert settings.interval == timedelta(hours=6)


@pytest.mark.parametrize("hours", ["0", "-3", "soon"])
def test_an_unusable_interval_falls_back_to_a_day(hours: str) -> None:
    assert ingest_settings_from_env({"NARRATIVE_INGEST_INTERVAL_HOURS": hours}).interval == _DAY


async def test_with_nothing_collected_the_first_tick_collects() -> None:
    snapshots = InMemorySnapshotStore()
    cycle = _Cycle(snapshots)
    scheduler = _scheduler(snapshots, cycle)

    await scheduler.tick()

    assert cycle.calls == 1
    status = await scheduler.status()
    assert status["last_collected_at"] == _NOW.isoformat()
    assert status["last_error"] is None


async def test_a_recent_collection_is_not_repeated() -> None:
    snapshots = InMemorySnapshotStore()
    await snapshots.put("radar", _NOW - timedelta(hours=2), {"narratives": []})
    cycle = _Cycle(snapshots)

    await _scheduler(snapshots, cycle).tick()

    assert cycle.calls == 0


async def test_an_old_collection_is_due_again() -> None:
    snapshots = InMemorySnapshotStore()
    await snapshots.put("radar", _NOW - timedelta(hours=25), {"narratives": []})
    cycle = _Cycle(snapshots)

    await _scheduler(snapshots, cycle).tick()

    assert cycle.calls == 1


async def test_the_wait_is_what_is_left_of_the_interval() -> None:
    snapshots = InMemorySnapshotStore()
    await snapshots.put("radar", _NOW - timedelta(hours=20), {"narratives": []})

    assert await _scheduler(snapshots, _Cycle(snapshots)).seconds_until_due() == pytest.approx(4 * 3600)


async def test_a_failed_cycle_is_reported_and_retried_sooner() -> None:
    snapshots = InMemorySnapshotStore()
    cycle = _Cycle(snapshots, fail=True)
    scheduler = _scheduler(snapshots, cycle)

    await scheduler.tick()

    status = await scheduler.status()
    assert status["last_error"] == "coingecko unreachable"
    assert status["last_collected_at"] is None
    assert scheduler.retry_seconds() < _DAY.total_seconds()


async def test_the_status_route_says_whether_anything_was_collected() -> None:
    snapshots = InMemorySnapshotStore()
    scheduler = _scheduler(snapshots, _Cycle(snapshots))
    app = create_app(InMemoryFeatureStore(), snapshots, scheduler=scheduler)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        body = (await client.get("/ingest/status")).json()

    assert body == {
        "enabled": True,
        "interval_hours": 24.0,
        "running": False,
        "last_collected_at": None,
        "last_error": None,
    }


async def test_without_a_scheduler_the_status_says_collection_is_off() -> None:
    app = create_app(InMemoryFeatureStore(), InMemorySnapshotStore())

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        body = (await client.get("/ingest/status")).json()

    assert body["enabled"] is False
    assert body["last_collected_at"] is None
