"""The runner's HTTP surface: what it decided, and whether its loop is alive."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from platform_security import Role
from service_hardening_utils import bearer, get_test_jwt_settings
from strategy_runner_svc.config import RunnerSettings
from strategy_runner_svc.decision import Bar, Decision
from strategy_runner_svc.main import RunnerLoop, create_app
from strategy_runner_svc.store import Barriers, InMemoryRunnerStore
from strategy_runner_svc.tick import Position, RunnerDeps, TickSummary

from platform_risk.contracts import RiskCheckResult, RiskRequest, RiskResponse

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


def _close_client(store: InMemoryRunnerStore, position: Position | None) -> TestClient:
    bar = Bar(open_time=datetime(2026, 12, 22, 9, 59, tzinfo=UTC), open=1, high=1, low=1, close=100.0, volume=1)

    async def bars(symbol: str, interval: str, limit: int) -> list[Bar]:
        return [bar]

    async def position_of(strategy_id: str, symbol: str) -> Position | None:
        return position

    async def evaluate(request: RiskRequest) -> RiskResponse:
        return RiskResponse(verdict="approved", checks_passed=[RiskCheckResult(check_name="kill_switch", passed=True)])

    async def publish(subject: str, envelope: object) -> None:
        return None

    async def nothing(*_: object) -> None:
        return None

    deps = RunnerDeps(
        approved_strategies=nothing,  # type: ignore[arg-type]
        strategy=nothing,  # type: ignore[arg-type]
        closed_bars=bars,
        position_of=position_of,
        paper_equity=nothing,  # type: ignore[arg-type]
        evaluate=evaluate,
        publish=publish,
        store=store,
        now=lambda: datetime(2026, 12, 22, 10, 0, 30, tzinfo=UTC),
    )
    return TestClient(create_app(_settings(), store=store, jwt_settings=get_test_jwt_settings(), deps=deps))


_OPERATOR = {"subject": "api-gateway", "roles": [Role.GATEWAY]}
_CLOSE = {"strategy_id": "s-v1", "symbol": "BTC-USDT", "actor": "alice"}


async def test_closing_a_position_by_hand_reports_the_verdict_and_lists_it() -> None:
    store = InMemoryRunnerStore()
    with _close_client(store, Position(side="long", quantity=0.5)) as client:
        resp = client.post("/api/v1/runner/close", json=_CLOSE, headers=bearer(**_OPERATOR))
        again = client.post("/api/v1/runner/close", json=_CLOSE, headers=bearer(**_OPERATOR))
        listed = client.get("/api/v1/runner/decisions", params={"strategy_id": "s-v1"}).json()
    assert resp.status_code == 200
    assert resp.json()["verdict"] == "approved"
    assert again.status_code == 409
    [manual] = listed["manual_closes"]
    assert (manual["actor"], manual["direction"], manual["verdict"]) == ("alice", "close_long", "approved")


async def test_closing_with_no_position_is_not_found() -> None:
    with _close_client(InMemoryRunnerStore(), None) as client:
        resp = client.post("/api/v1/runner/close", json=_CLOSE, headers=bearer(**_OPERATOR))
    assert resp.status_code == 404


async def test_closing_by_hand_needs_a_token() -> None:
    with _close_client(InMemoryRunnerStore(), None) as client:
        assert client.post("/api/v1/runner/close", json=_CLOSE).status_code == 401
