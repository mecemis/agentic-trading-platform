"""A registry strategy moves a stage only on a backtest run promotion-svc reads itself.

The caller (the dashboard, through the gateway) names a run; promotion-svc
fetches its trades from backtest-engine, checks it is this strategy as
defined, computes the deflated Sharpe ratio against the other runs tried for
the family, runs the stage's gates and, only then, records the stage in the
registry. It is the only writer of a strategy's stage.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from platform_security import Role
from promotion_svc.clients import UpstreamError
from promotion_svc.config import PromotionSettings
from promotion_svc.gate_settings import InMemoryGateSettingsStore
from promotion_svc.main import create_app
from promotion_svc.store import InMemoryCandidateStore
from service_hardening_utils import bearer, get_test_jwt_settings

pytestmark = pytest.mark.unit

GATEWAY = bearer(subject="api-gateway", roles=[Role.GATEWAY])
OPERATOR = bearer(subject="op", roles=[Role.OPERATOR])
VIEWER = bearer(subject="viewer", roles=[Role.VIEWER])
SID = "my-breakout-v1"
BASE = f"/api/v1/promotion/strategies/{SID}"
PARAMS = {"volume_ratio_threshold": 2.0}


def _trades(win: float, loss: float = -150.0, n: int = 240) -> list[dict[str, Any]]:
    start = datetime(2026, 1, 1)
    return [
        {
            "symbol": "ETH-USDT",
            "direction": "long",
            "entry_price": 100.0,
            "exit_price": 101.0,
            "quantity": 1.0,
            "pnl": loss if i % 3 == 0 else win,
            "entry_at": (start + timedelta(days=i)).isoformat(),
            "exit_at": (start + timedelta(days=i, hours=6)).isoformat(),
            "exit_reason": "signal",
        }
        for i in range(n)
    ]


def _run(job_id: str, trades: list[dict[str, Any]], **job: Any) -> dict[str, Any]:
    return {
        "job": {
            "job_id": job_id,
            "strategy_id": SID,
            "strategy_family": "breakout",
            "status": "completed",
            "symbol": "ETH-USDT",
            "interval": "1h",
            "is_research_override": False,
            "overrides": None,
            "config_snapshot": PARAMS,
            "initial_capital": 100_000.0,
            **job,
        },
        "result": {"trades": trades},
    }


class FakeRegistry:
    def __init__(self) -> None:
        self.strategy: dict[str, Any] | None = {
            "strategy_id": SID,
            "family": "breakout",
            "name": "My breakout",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "parameters": PARAMS,
            "parameter_bounds": {},
            "symbols": ["ETH-USDT"],
            "intervals": ["1h"],
            "current_stage": "proposed",
        }
        self.recorded: list[tuple[str, str]] = []
        self.fail_writes = False

    async def get_strategy(self, strategy_id: str) -> dict[str, Any] | None:
        return dict(self.strategy) if self.strategy and strategy_id == SID else None

    async def record_stage(self, strategy_id: str, stage: str, **_: Any) -> None:
        if self.fail_writes:
            raise UpstreamError("strategy-registry", "connection refused")
        assert self.strategy is not None
        self.recorded.append((strategy_id, stage))
        self.strategy["current_stage"] = stage


class FakeBacktests:
    def __init__(self) -> None:
        # Two other runs tried for the family, so the DSR has a cohort.
        self.runs: dict[str, dict[str, Any]] = {
            "trial-a": _run("trial-a", _trades(100.0), is_research_override=True, overrides={"x": 1}),
            "trial-b": _run("trial-b", _trades(80.0), is_research_override=True, overrides={"x": 2}),
        }

    async def get_result(self, job_id: str) -> dict[str, Any] | None:
        return self.runs.get(job_id)

    async def family_runs(self, family: str) -> list[dict[str, Any]]:
        return [r["job"] for r in self.runs.values() if r["job"]["strategy_family"] == family]


def _stored(client: TestClient) -> list[Any]:
    return list(client.get("/api/v1/promotion/candidates", headers=VIEWER).json())


@pytest.fixture()
def env() -> tuple[TestClient, FakeRegistry, FakeBacktests]:
    registry, backtests = FakeRegistry(), FakeBacktests()
    app = create_app(
        settings=PromotionSettings(auth_required=True, rate_limit_requests=1000),
        jwt_settings=get_test_jwt_settings(),
        store=InMemoryCandidateStore(),
        gate_store=InMemoryGateSettingsStore(),
        registry=registry,
        backtests=backtests,
    )
    return TestClient(app), registry, backtests


def _advance(client: TestClient, job_id: str, headers: dict[str, str] = GATEWAY) -> Any:
    return client.post(f"{BASE}/advance", json={"job_id": job_id, "operator": "owner"}, headers=headers)


def test_a_fresh_strategy_is_at_proposed_with_backtested_next(env: Any) -> None:
    client, _, _ = env
    body = client.get(BASE, headers=VIEWER).json()
    assert body["stage"] == "proposed"
    assert body["registry_stage"] == "proposed"
    assert body["next_stage"] == "backtested"
    assert body["needs_approval"] is False
    assert body["evidence"] == []


def test_a_passing_run_advances_the_strategy_and_records_the_stage_in_the_registry(env: Any) -> None:
    client, registry, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0))

    resp = _advance(client, "run-1")

    assert resp.status_code == 200, resp.text
    assert resp.json()["stage"] == "backtested"
    assert registry.recorded == [(SID, "backtested")]
    evidence = resp.json()["evidence"]
    assert [(e["stage"], e["job_id"]) for e in evidence] == [("backtested", "run-1")]
    assert all(g["passed"] for g in evidence[0]["gates"])


def test_after_backtested_the_next_step_is_approval(env: Any) -> None:
    client, registry, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0))
    backtests.runs["run-2"] = _run("run-2", _trades(300.0))
    _advance(client, "run-1")

    state = client.get(BASE, headers=VIEWER).json()
    resp = _advance(client, "run-2")

    assert (state["next_stage"], state["needs_approval"]) == ("approved", True)
    assert resp.status_code == 409
    assert registry.recorded == [(SID, "backtested")]


def test_a_run_with_other_parameters_is_refused_and_nothing_is_recorded(env: Any) -> None:
    client, registry, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0), config_snapshot={"volume_ratio_threshold": 1.5})

    resp = _advance(client, "run-1")

    assert resp.status_code == 422
    assert "other parameters" in resp.json()["detail"]["problems"][0]
    assert registry.recorded == []


def test_a_losing_run_fails_the_gates_and_nothing_moves(env: Any) -> None:
    client, registry, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(100.0, loss=-400.0))

    resp = _advance(client, "run-1")

    assert resp.status_code == 422
    assert "min_net_pnl" in resp.json()["detail"]["blocking"]
    assert resp.json()["detail"]["failures"]
    assert registry.recorded == []
    assert client.get(BASE, headers=VIEWER).json()["stage"] == "proposed"


def test_without_other_runs_of_the_family_the_dsr_gate_cannot_pass(env: Any) -> None:
    client, _, backtests = env
    backtests.runs = {"run-1": _run("run-1", _trades(300.0))}

    resp = _advance(client, "run-1")

    assert resp.status_code == 422
    assert resp.json()["detail"]["blocking"] == ["min_dsr"]


def test_the_same_run_cannot_be_the_evidence_for_two_stages(env: Any) -> None:
    client, _, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0))
    _advance(client, "run-1")

    resp = client.post(f"{BASE}/approve", json={"job_id": "run-1", "note": "again"}, headers=GATEWAY)

    assert resp.status_code == 422
    assert "already the evidence" in resp.json()["detail"]["problems"][0]


def test_an_unknown_run_or_strategy_is_404(env: Any) -> None:
    client, _, _ = env
    assert _advance(client, "nope-0000").status_code == 404
    assert client.get("/api/v1/promotion/strategies/other-v1", headers=VIEWER).status_code == 404


def test_a_retired_strategy_does_not_move(env: Any) -> None:
    client, registry, backtests = env
    registry.strategy["current_stage"] = "retired"
    backtests.runs["run-1"] = _run("run-1", _trades(300.0))

    resp = _advance(client, "run-1")

    assert resp.status_code == 409
    assert registry.recorded == []


def test_a_retired_strategy_reports_retired_with_nothing_next(env: Any) -> None:
    client, registry, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0))
    assert _advance(client, "run-1").status_code == 200
    registry.strategy["current_stage"] = "retired"

    body = client.get(BASE, headers=VIEWER).json()

    assert (body["stage"], body["next_stage"], body["in_sync"]) == ("retired", None, True)
    assert [e["stage"] for e in body["evidence"]] == ["backtested"]


async def _walk_to_backtested(client: TestClient, backtests: FakeBacktests) -> None:
    backtests.runs["run-0"] = _run("run-0", _trades(300.0))
    assert _advance(client, "run-0").status_code == 200


@pytest.mark.asyncio
async def test_approval_is_its_own_step_and_records_who_approved(env: Any) -> None:
    client, registry, backtests = env
    await _walk_to_backtested(client, backtests)
    state = client.get(BASE, headers=VIEWER).json()
    assert state["next_stage"] == "approved"
    assert state["needs_approval"] is True
    backtests.runs["run-9"] = _run("run-9", _trades(300.0))
    assert _advance(client, "run-9").status_code == 409

    resp = client.post(
        f"{BASE}/approve", json={"job_id": "run-9", "note": "paper only", "operator": "owner"}, headers=GATEWAY
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["stage"] == "approved"
    assert resp.json()["approved_by"] == "owner"
    assert registry.recorded[-1] == (SID, "approved")


def test_approve_before_the_last_stage_is_refused(env: Any) -> None:
    client, _, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0))
    resp = client.post(f"{BASE}/approve", json={"job_id": "run-1", "note": "x"}, headers=GATEWAY)
    assert resp.status_code == 409


def test_a_failed_registry_write_is_caught_up_on_the_next_call(env: Any) -> None:
    client, registry, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0))
    backtests.runs["run-2"] = _run("run-2", _trades(300.0))
    registry.fail_writes = True

    assert _advance(client, "run-1").status_code == 502
    state = client.get(BASE, headers=VIEWER).json()
    assert (state["stage"], state["registry_stage"], state["in_sync"]) == ("backtested", "proposed", False)

    registry.fail_writes = False
    resp = client.post(f"{BASE}/approve", json={"job_id": "run-2", "note": "ok"}, headers=GATEWAY)
    assert resp.status_code == 200, resp.text
    assert registry.recorded == [(SID, "backtested"), (SID, "approved")]


def test_a_registry_stage_set_outside_promotion_blocks_until_resolved(env: Any) -> None:
    client, registry, backtests = env
    registry.strategy["current_stage"] = "sandbox"
    backtests.runs["run-1"] = _run("run-1", _trades(300.0))
    assert _advance(client, "run-1").status_code == 409


def test_a_viewer_cannot_advance_but_an_operator_can(env: Any) -> None:
    client, _, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0))
    assert _advance(client, "run-1", headers=VIEWER).status_code == 403
    assert _advance(client, "run-1", headers=OPERATOR).status_code == 200


def test_a_job_id_that_is_not_an_id_is_refused(env: Any) -> None:
    client, _, _ = env
    assert _advance(client, "../../x").status_code == 422


def test_a_refused_advance_stores_no_candidate(env: Any) -> None:
    client, _, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(100.0, loss=-400.0))

    assert _advance(client, "nope-0000").status_code == 404
    assert _advance(client, "run-1").status_code == 422
    assert _stored(client) == []


GATES = {
    "min_trades": 3,
    "min_sharpe": 0.0,
    "max_drawdown_pct": 100.0,
    "min_win_rate": 0.0,
    "min_profit_factor": 1.0,
    "min_psr": 0.0,
    "min_dsr": 0.0,
}


def test_saved_gates_are_used_by_the_next_advance(env: Any) -> None:
    client, registry, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0, n=5))
    assert _advance(client, "run-1").status_code == 422  # 5 trades < 30

    assert client.put("/api/v1/promotion/gates/backtested", json=GATES, headers=GATEWAY).status_code == 200
    resp = _advance(client, "run-1")

    assert resp.status_code == 200, resp.text
    assert registry.recorded == [(SID, "backtested")]


def test_a_refusal_lists_each_failed_gate_with_threshold_and_actual(env: Any) -> None:
    client, _, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0, n=20))

    detail = _advance(client, "run-1").json()["detail"]

    failed = {g["gate"]: g for g in detail["gates"]}
    assert failed["min_trades"]["criteria"] == {"min_trades": 30}
    assert failed["min_trades"]["actual"] == {"total_trades": 20}
    assert failed["min_trades"]["reason"] == "Need 30 trades, have 20"
    assert set(failed) == set(detail["blocking"])


# --- Trading without the gates ---------------------------------------------


class RecordingRegistry(FakeRegistry):
    def __init__(self) -> None:
        super().__init__()
        self.writes: list[dict[str, Any]] = []

    async def record_stage(self, strategy_id: str, stage: str, **kwargs: Any) -> None:
        await super().record_stage(strategy_id, stage)
        self.writes.append({"stage": stage, **kwargs})


def _skip(client: TestClient, note: str | None = "try it on paper") -> Any:
    body: dict[str, Any] = {"operator": "owner"}
    if note is not None:
        body["note"] = note
    return client.post(f"{BASE}/skip-gates", json=body, headers=GATEWAY)


def test_skip_moves_a_proposed_strategy_to_approved_without_a_run(env: Any) -> None:
    client, registry, _ = env

    resp = _skip(client)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["stage"], body["next_stage"], body["gates_skipped"]) == ("approved", None, True)
    assert body["approved_by"] == "owner"
    assert body["evidence"][-1]["gates_skipped"] is True
    assert body["evidence"][-1]["gates"] == []
    assert registry.recorded == [(SID, "approved")]


def test_skip_from_backtested(env: Any) -> None:
    client, registry, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0))
    assert _advance(client, "run-1").status_code == 200

    resp = _skip(client, note=None)

    assert resp.status_code == 200, resp.text
    assert registry.recorded == [(SID, "backtested"), (SID, "approved")]
    assert [e["gates_skipped"] for e in resp.json()["evidence"]] == [False, True]


def test_an_approval_on_evidence_is_not_marked_as_skipped(env: Any) -> None:
    client, _, backtests = env
    backtests.runs["run-1"] = _run("run-1", _trades(300.0))
    backtests.runs["run-2"] = _run("run-2", _trades(300.0))
    _advance(client, "run-1")

    resp = client.post(f"{BASE}/approve", json={"job_id": "run-2", "note": "ok"}, headers=GATEWAY)

    assert resp.json()["gates_skipped"] is False


def test_skip_is_recorded_in_the_registry_as_gates_skipped() -> None:
    registry = RecordingRegistry()
    app = create_app(
        settings=PromotionSettings(auth_required=True, rate_limit_requests=1000),
        jwt_settings=get_test_jwt_settings(),
        store=InMemoryCandidateStore(),
        gate_store=InMemoryGateSettingsStore(),
        registry=registry,
        backtests=FakeBacktests(),
    )

    assert _skip(TestClient(app)).status_code == 200

    write = registry.writes[-1]
    assert write["stage"] == "approved"
    assert write["gate_checks"] == {"gates_skipped": True}
    assert write["promoted_by"] == "owner"
    assert "without the gates" in write["notes"]
    assert "try it on paper" in write["notes"]


def test_skip_twice_is_a_conflict(env: Any) -> None:
    client, registry, _ = env
    _skip(client)

    resp = _skip(client)

    assert resp.status_code == 409
    assert registry.recorded == [(SID, "approved")]


def test_skip_of_a_retired_strategy_is_a_conflict(env: Any) -> None:
    client, registry, _ = env
    registry.strategy["current_stage"] = "retired"

    assert _skip(client).status_code == 409
    assert registry.recorded == []


def test_a_viewer_cannot_skip_the_gates(env: Any) -> None:
    client, _, _ = env
    assert client.post(f"{BASE}/skip-gates", json={}, headers=VIEWER).status_code == 403


def test_skipped_strategies_are_listed(env: Any) -> None:
    client, _, _ = env
    assert client.get("/api/v1/promotion/strategies/skipped", headers=VIEWER).json() == {"strategy_ids": []}
    _skip(client)

    resp = client.get("/api/v1/promotion/strategies/skipped", headers=VIEWER)

    assert resp.json() == {"strategy_ids": [SID]}
