"""Service-hardening integration tests for promotion-svc."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from platform_security import Role
from promotion_svc.config import PromotionSettings
from promotion_svc.main import create_app
from promotion_svc.store import InMemoryCandidateStore
from service_hardening_utils import bearer, get_test_jwt_settings

from platform_models.enums import PromotionStage


def _make_client() -> tuple[TestClient, InMemoryCandidateStore]:
    settings = PromotionSettings(
        auth_required=True,
        rate_limit_requests=1000,
    )
    store = InMemoryCandidateStore()
    app = create_app(
        settings=settings,
        jwt_settings=get_test_jwt_settings(),
        store=store,
    )
    return TestClient(app), store


@pytest.fixture()
def client() -> TestClient:
    c, _ = _make_client()
    return c


_CREATE_PAYLOAD = {
    "strategy_family": "ma_crossover",
    "name": "fast_slow",
    "version": "v1",
    "parameters": {"fast": 10, "slow": 30},
    "symbols": ["BTCUSDT"],
    "lineage": {
        "origin": "manual",
        "mutation_description": "initial",
    },
}


_EVIDENCE = {
    "trades": [{"direction": "long", "entry_price": 1, "exit_price": 2, "quantity": 1, "pnl": 1}],
}


@pytest.mark.unit
def test_health_open(client: TestClient) -> None:
    assert client.get("/health").status_code == 200


@pytest.mark.unit
def test_list_without_token_is_401(client: TestClient) -> None:
    assert client.get("/api/v1/promotion/candidates").status_code == 401


@pytest.mark.unit
def test_list_with_viewer_ok(client: TestClient) -> None:
    resp = client.get(
        "/api/v1/promotion/candidates",
        headers=bearer(subject="viewer", roles=[Role.VIEWER]),
    )
    assert resp.status_code == 200


@pytest.mark.unit
def test_create_with_viewer_is_403(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/promotion/candidates",
        json=_CREATE_PAYLOAD,
        headers=bearer(subject="viewer", roles=[Role.VIEWER]),
    )
    assert resp.status_code == 403


@pytest.mark.unit
def test_create_with_analyst_ok(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/promotion/candidates",
        json=_CREATE_PAYLOAD,
        headers=bearer(subject="analyst", roles=[Role.ANALYST]),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["strategy_family"] == "ma_crossover"


@pytest.mark.unit
def test_create_is_idempotent_by_identity(client: TestClient) -> None:
    """Second create with same identity must return the same candidate."""
    headers = bearer(subject="analyst", roles=[Role.ANALYST])
    first = client.post("/api/v1/promotion/candidates", json=_CREATE_PAYLOAD, headers=headers)
    second = client.post("/api/v1/promotion/candidates", json=_CREATE_PAYLOAD, headers=headers)
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["candidate_id"] == second.json()["candidate_id"]

    list_resp = client.get(
        "/api/v1/promotion/candidates",
        headers=bearer(subject="viewer", roles=[Role.VIEWER]),
    )
    assert len(list_resp.json()) == 1


@pytest.mark.unit
def test_advance_with_analyst_is_403(client: TestClient) -> None:
    """Analyst lacks PROMOTE_STRATEGY — advance must be forbidden."""
    analyst = bearer(subject="analyst", roles=[Role.ANALYST])
    created = client.post("/api/v1/promotion/candidates", json=_CREATE_PAYLOAD, headers=analyst)
    cid = created.json()["candidate_id"]

    resp = client.post(
        f"/api/v1/promotion/candidates/{cid}/advance",
        json={"target_stage": PromotionStage.BACKTESTED},
        headers=analyst,
    )
    assert resp.status_code == 403


@pytest.mark.unit
def test_advance_blocks_approved_target(client: TestClient) -> None:
    """Advance must refuse APPROVED/LIVE targets (scope-laundering guard)."""
    analyst = bearer(subject="analyst", roles=[Role.ANALYST])
    operator = bearer(subject="op", roles=[Role.OPERATOR])
    created = client.post("/api/v1/promotion/candidates", json=_CREATE_PAYLOAD, headers=analyst)
    cid = created.json()["candidate_id"]

    resp = client.post(
        f"/api/v1/promotion/candidates/{cid}/advance",
        json={"target_stage": PromotionStage.APPROVED, "evidence": _EVIDENCE},
        headers=operator,
    )
    assert resp.status_code == 403


@pytest.mark.unit
def test_approve_without_evidence_is_refused(client: TestClient) -> None:
    """An approval carries the evidence its gates are computed from (see test_gated_transitions)."""
    analyst = bearer(subject="analyst", roles=[Role.ANALYST])
    operator = bearer(subject="op", roles=[Role.OPERATOR])
    created = client.post("/api/v1/promotion/candidates", json=_CREATE_PAYLOAD, headers=analyst)
    cid = created.json()["candidate_id"]

    resp = client.post(
        f"/api/v1/promotion/candidates/{cid}/approve",
        json={"approval_note": "looks good"},
        headers=operator,
    )
    assert resp.status_code == 422
