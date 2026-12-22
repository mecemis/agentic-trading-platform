"""The runner's HTTP surface: what it decided, and whether its loop is alive."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from platform_security import Role
from service_hardening_utils import bearer, get_test_jwt_settings
from strategy_runner_svc.config import RunnerSettings
from strategy_runner_svc.decision import Decision
from strategy_runner_svc.main import RunnerLoop, create_app
from strategy_runner_svc.store import Barriers, InMemoryRunnerStore
from strategy_runner_svc.tick import TickSummary

pytestmark = pytest.mark.unit

BAR = datetime(2026, 12, 22, 9, tzinfo=UTC)


def _settings() -> RunnerSettings:
    return RunnerSettings(loop_enabled=False, use_postgres_store=False)


async def _store_with_one_decision() -> InMemoryRunnerStore:
    store = InMemoryRunnerStore()
    await store.claim("s-v1", BAR, Decision(action="open", direction="long", reason="momentum long"))
    await store.finish("s-v1", BAR, intent_id="i-1", verdict="approved", detail=None)
    await store.claim("other-v1", BAR, Decision(action="hold", direction=None, reason="no signal"))
    return store


async def test_recent_decisions_of_one_strategy() -> None:
    store = await _store_with_one_decision()
    with TestClient(create_app(_settings(), store=store)) as client:
        body = client.get("/api/v1/runner/decisions", params={"strategy_id": "s-v1"}).json()
    [row] = body["decisions"]
    assert (row["strategy_id"], row["action"], row["direction"], row["verdict"]) == ("s-v1", "open", "long", "approved")
    assert row["bar_open_time"] == BAR.isoformat()


async def test_a_malformed_strategy_id_is_refused() -> None:
    with TestClient(create_app(_settings(), store=InMemoryRunnerStore())) as client:
        assert client.get("/api/v1/runner/decisions", params={"strategy_id": "x;drop"}).status_code == 422


async def test_status_reports_the_loop_and_the_last_tick() -> None:
    with TestClient(create_app(_settings(), store=InMemoryRunnerStore())) as client:
        body = client.get("/api/v1/runner/status").json()
    assert body["loop_enabled"] is False
    assert body["last_tick"] is None


async def test_a_closed_candle_wakes_the_loop_before_its_poll_interval() -> None:
    ticks: list[int] = []

    async def tick() -> TickSummary:
        ticks.append(1)
        return TickSummary()

    loop = RunnerLoop(tick, poll_seconds=3600, settle_seconds=0)
    task = asyncio.create_task(loop.run())
    await asyncio.sleep(0.01)
    assert len(ticks) == 1  # one tick at start
    await loop.on_candle_closed({"payload": {"symbol": "BTC-USDT", "interval": "1m"}})
    await asyncio.sleep(0.01)
    task.cancel()
    assert len(ticks) == 2
    assert loop.last_summary is not None


def _authed() -> TestClient:
    return TestClient(create_app(_settings(), store=_STORE, jwt_settings=get_test_jwt_settings()))


_STORE = InMemoryRunnerStore()


async def test_clearing_barriers_reports_how_many_were_dropped() -> None:
    await _STORE.set_barriers("a-v1", Barriers(side="long", stop_loss=90.0, take_profit=None))
    await _STORE.set_barriers("b-v1", Barriers(side="short", stop_loss=110.0, take_profit=80.0))
    with _authed() as client:
        resp = client.post("/api/v1/runner/barriers/clear", headers=bearer(subject="api-gateway", roles=[Role.GATEWAY]))
    assert resp.status_code == 200
    assert resp.json() == {"cleared": 2}
    assert await _STORE.held_strategy_ids() == []


async def test_clearing_barriers_needs_a_token() -> None:
    with _authed() as client:
        assert client.post("/api/v1/runner/barriers/clear").status_code == 401
