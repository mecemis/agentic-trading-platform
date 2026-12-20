"""A candidate moves one stage at a time, and only on evidence that passes the gates.

The pure gate logic (``evaluate_promotion``) has its own tests; these pin that
the HTTP endpoints use it, so no caller can skip a stage or approve a
strategy whose numbers do not clear the bar.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from platform_security import Role
from promotion_svc.config import PromotionSettings
from promotion_svc.main import create_app
from promotion_svc.store import InMemoryCandidateStore
from service_hardening_utils import bearer, get_test_jwt_settings

from platform_models.enums import PromotionStage

pytestmark = pytest.mark.unit

ANALYST = bearer(subject="analyst", roles=[Role.ANALYST])
OPERATOR = bearer(subject="op", roles=[Role.OPERATOR])
BASE = "/api/v1/promotion/candidates"
CREATE = {
    "strategy_family": "ma_crossover",
    "name": "fast_slow",
    "version": "v1",
    "parameters": {"fast": 10, "slow": 30},
    "symbols": ["BTCUSDT"],
    "lineage": {"origin": "manual", "mutation_description": "initial"},
}


def _trades(win: float, loss: float, n: int = 240) -> list[dict[str, Any]]:
    start = datetime(2026, 1, 1)
    return [
        {
            "symbol": "BTCUSDT",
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


#: Clears every tier, approved included, once the cohort of tried variants is given.
PASSING = {"trades": _trades(300.0, -150.0), "sr_trials_in_cohort": [0.05, 0.1, 0.08]}
#: Loses money: fails the profit and risk gates at every stage.
FAILING = {"trades": _trades(100.0, -400.0), "sr_trials_in_cohort": [0.05, 0.1, 0.08]}


@pytest.fixture()
def env() -> tuple[TestClient, InMemoryCandidateStore]:
    store = InMemoryCandidateStore()
    app = create_app(
        settings=PromotionSettings(auth_required=True, rate_limit_requests=1000),
        jwt_settings=get_test_jwt_settings(),
        store=store,
    )
    return TestClient(app), store


def _create(client: TestClient) -> str:
    return str(client.post(BASE, json=CREATE, headers=ANALYST).json()["candidate_id"])


async def _put_at(store: InMemoryCandidateStore, cid: str, stage: str) -> None:
    candidate = await store.get(cid)
    assert candidate is not None
    await store.save(dataclasses.replace(candidate, current_stage=stage))


def test_advancing_on_passing_evidence_moves_one_stage_and_keeps_the_evidence(env: Any) -> None:
    client, _ = env
    cid = _create(client)

    resp = client.post(
        f"{BASE}/{cid}/advance", json={"target_stage": "backtested", "evidence": PASSING}, headers=OPERATOR
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["current_stage"] == PromotionStage.BACKTESTED
    assert resp.json()["n_artifacts"] == 1


def test_a_stage_cannot_be_skipped(env: Any) -> None:
    client, _ = env
    cid = _create(client)

    resp = client.post(
        f"{BASE}/{cid}/advance", json={"target_stage": "sh_validated", "evidence": PASSING}, headers=OPERATOR
    )

    assert resp.status_code == 409
    assert "backtested" in resp.json()["detail"]


def test_evidence_that_fails_the_gates_is_refused_and_the_stage_stays(env: Any) -> None:
    client, _ = env
    cid = _create(client)

    resp = client.post(
        f"{BASE}/{cid}/advance", json={"target_stage": "backtested", "evidence": FAILING}, headers=OPERATOR
    )

    assert resp.status_code == 422
    assert "min_sharpe_ratio" in resp.json()["detail"]["blocking"]
    assert client.get(f"{BASE}/{cid}", headers=OPERATOR).json()["current_stage"] == PromotionStage.PROPOSED


def test_advancing_without_evidence_is_a_validation_error(env: Any) -> None:
    client, _ = env
    cid = _create(client)

    resp = client.post(f"{BASE}/{cid}/advance", json={"target_stage": "backtested"}, headers=OPERATOR)

    assert resp.status_code == 422


async def test_approval_needs_the_shadow_stage_first(env: Any) -> None:
    client, store = env
    cid = _create(client)
    await _put_at(store, cid, PromotionStage.SB_VALIDATED)

    resp = client.post(f"{BASE}/{cid}/approve", json={"approval_note": "ok", "evidence": PASSING}, headers=OPERATOR)

    assert resp.status_code == 409


async def test_approval_on_evidence_below_the_approved_tier_is_refused(env: Any) -> None:
    client, store = env
    cid = _create(client)
    await _put_at(store, cid, PromotionStage.SH_VALIDATED)

    resp = client.post(f"{BASE}/{cid}/approve", json={"approval_note": "ok", "evidence": FAILING}, headers=OPERATOR)

    assert resp.status_code == 422
    assert client.get(f"{BASE}/{cid}", headers=OPERATOR).json()["current_stage"] == PromotionStage.SH_VALIDATED


async def test_an_operator_approves_a_shadow_validated_candidate_whose_evidence_passes(env: Any) -> None:
    client, store = env
    cid = _create(client)
    await _put_at(store, cid, PromotionStage.SH_VALIDATED)

    resp = client.post(f"{BASE}/{cid}/approve", json={"approval_note": "ok", "evidence": PASSING}, headers=OPERATOR)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["current_stage"] == PromotionStage.APPROVED
    assert body["approved_by"] == "op"
    assert body["n_artifacts"] == 1


async def test_a_rejected_candidate_cannot_advance(env: Any) -> None:
    client, store = env
    cid = _create(client)
    candidate = await store.get(cid)
    await store.save(dataclasses.replace(candidate, is_active=False, rejection_reason="retired"))

    resp = client.post(
        f"{BASE}/{cid}/advance", json={"target_stage": "backtested", "evidence": PASSING}, headers=OPERATOR
    )

    assert resp.status_code == 409
