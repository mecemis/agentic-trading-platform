"""Gate thresholds an operator saves per step, served and checked by promotion-svc."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from platform_security import Role
from promotion_svc.config import PromotionSettings
from promotion_svc.gate_settings import InMemoryGateSettingsStore
from promotion_svc.main import create_app
from promotion_svc.store import InMemoryCandidateStore
from service_hardening_utils import bearer, get_test_jwt_settings

pytestmark = pytest.mark.unit

GATEWAY = bearer(subject="api-gateway", roles=[Role.GATEWAY])
VIEWER = bearer(subject="viewer", roles=[Role.VIEWER])
URL = "/api/v1/promotion/gates"
APPROVED = {
    "min_trades": 12,
    "min_sharpe": 0.4,
    "max_drawdown_pct": 30.0,
    "min_win_rate": 0.25,
    "min_profit_factor": 1.05,
    "min_psr": 0.5,
    "min_dsr": 0.4,
}


@pytest.fixture()
def client() -> TestClient:
    app = create_app(
        settings=PromotionSettings(auth_required=True, rate_limit_requests=1000),
        jwt_settings=get_test_jwt_settings(),
        store=InMemoryCandidateStore(),
        gate_store=InMemoryGateSettingsStore(),
    )
    return TestClient(app)


def _stage(body: dict[str, Any], stage: str) -> dict[str, Any]:
    return dict(body["stages"][stage])


def test_gates_report_defaults_when_nothing_is_saved(client: TestClient) -> None:
    body = client.get(URL, headers=VIEWER).json()

    approved = _stage(body, "approved")
    assert approved["custom"] is False
    assert approved["values"] == approved["defaults"]
    assert approved["values"]["min_sharpe"] == 0.75
    assert _stage(body, "backtested")["values"]["min_sharpe"] == 0.5
    assert set(body["stages"]) == {"backtested", "approved"}
    assert body["bounds"]["min_trades"] == {"min": 1, "max": 1000, "integer": True}
    assert "min_net_pnl" not in approved["values"]


def test_saved_gates_are_served_as_custom(client: TestClient) -> None:
    resp = client.put(f"{URL}/approved", json=APPROVED, headers=GATEWAY)

    assert resp.status_code == 200, resp.text
    approved = _stage(client.get(URL, headers=VIEWER).json(), "approved")
    assert approved["custom"] is True
    assert approved["values"] == APPROVED
    assert approved["defaults"]["min_trades"] == 30


@pytest.mark.parametrize(
    "change",
    [{"min_dsr": 1.5}, {"min_trades": 0}, {"min_profit_factor": 0.9}, {"min_trades": 2.5}, {"min_net_pnl": -100}],
)
def test_out_of_bounds_or_unknown_gates_are_refused(client: TestClient, change: dict[str, Any]) -> None:
    resp = client.put(f"{URL}/approved", json={**APPROVED, **change}, headers=GATEWAY)

    assert resp.status_code == 422
    assert _stage(client.get(URL, headers=VIEWER).json(), "approved")["custom"] is False


def test_a_missing_gate_is_refused(client: TestClient) -> None:
    partial = {k: v for k, v in APPROVED.items() if k != "min_psr"}
    assert client.put(f"{URL}/approved", json=partial, headers=GATEWAY).status_code == 422


def test_only_the_two_steps_have_settings(client: TestClient) -> None:
    assert client.put(f"{URL}/sandbox", json=APPROVED, headers=GATEWAY).status_code == 404


def test_reset_returns_to_defaults(client: TestClient) -> None:
    client.put(f"{URL}/approved", json=APPROVED, headers=GATEWAY)

    resp = client.delete(f"{URL}/approved", headers=GATEWAY)

    assert resp.status_code == 200
    approved = _stage(resp.json(), "approved")
    assert approved["custom"] is False
    assert approved["values"]["min_trades"] == 30


def test_a_viewer_cannot_change_the_gates(client: TestClient) -> None:
    assert client.put(f"{URL}/approved", json=APPROVED, headers=VIEWER).status_code == 403
    assert client.delete(f"{URL}/approved", headers=VIEWER).status_code == 403


def test_the_request_model_matches_the_editable_gates() -> None:
    from evaluation_svc.metrics import EDITABLE_GATES
    from promotion_svc.gate_settings import GateValues

    assert set(GateValues.model_fields) == set(EDITABLE_GATES)
    for key, (kind, low, high) in EDITABLE_GATES.items():
        meta = {type(m).__name__: m for m in GateValues.model_fields[key].metadata}
        assert (meta["Ge"].ge, meta["Le"].le) == (low, high), key
        assert GateValues.model_fields[key].annotation is kind, key


async def test_a_store_round_trips_an_artifact_without_a_report() -> None:
    from promotion_svc.candidates import CandidateArtifact, CandidateLineage, create_candidate
    from promotion_svc.store import _report_from_json, _report_to_json

    artifact = CandidateArtifact(
        artifact_id="a1", artifact_type="gates_skipped", stage="approved", evaluation_report=None, gate_results=[]
    )
    candidate = create_candidate(
        "breakout", "x-v1", "1.0.0", {}, ["ETH-USDT"], CandidateLineage(None, None, "registry", "")
    )
    store = InMemoryCandidateStore()
    await store.save(type(candidate)(**{**candidate.__dict__, "current_stage": "approved", "artifacts": [artifact]}))

    assert (await store.get(candidate.candidate_id)).artifacts[0].evaluation_report is None  # type: ignore[union-attr]
    assert _report_to_json(None) == {}
    assert _report_from_json({}) is None
