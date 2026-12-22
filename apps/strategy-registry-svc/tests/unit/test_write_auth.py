"""Writes to the registry need a scope; reads stay open on the private network as before.

Auth runs before the handler, so these tests need no database: a request that
passes auth reaches the handler and fails there (500), which is not 401 or 403.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from platform_security import Role
from service_hardening_utils import bearer, get_test_jwt_settings
from strategy_registry_svc.routes import build_write_router, router

pytestmark = pytest.mark.unit

CREATE = ("POST", "/api/v1/strategies/")
UPDATE = ("PATCH", "/api/v1/strategies/s1")
PROMOTE = ("POST", "/api/v1/strategies/s1/promote")
RETIRE = ("POST", "/api/v1/strategies/s1/retire")
BODY = {"name": "x", "target_stage": "paper", "promoted_by": "op"}


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.include_router(build_write_router(jwt_settings=get_test_jwt_settings(), auth_required=True))
    return TestClient(app, raise_server_exceptions=False)


def _status(client: TestClient, route: tuple[str, str], role: Role | None) -> int:
    headers = bearer(subject="t", roles=[role]) if role else {}
    return client.request(route[0], route[1], json=BODY, headers=headers).status_code


@pytest.mark.parametrize("route", [CREATE, UPDATE, PROMOTE, RETIRE])
def test_a_write_without_a_token_is_refused(client: TestClient, route: tuple[str, str]) -> None:
    assert _status(client, route, None) == 401


@pytest.mark.parametrize("route", [CREATE, UPDATE, PROMOTE, RETIRE])
def test_a_viewer_cannot_write(client: TestClient, route: tuple[str, str]) -> None:
    assert _status(client, route, Role.VIEWER) == 403


def test_an_analyst_may_propose_but_not_promote_or_retire(client: TestClient) -> None:
    assert _status(client, CREATE, Role.ANALYST) not in (401, 403)
    assert _status(client, PROMOTE, Role.ANALYST) == 403
    assert _status(client, RETIRE, Role.ANALYST) == 403


def test_an_operator_may_retire_but_not_record_a_stage(client: TestClient) -> None:
    """A stage moves through promotion-svc's gates, not straight in the registry."""
    assert _status(client, PROMOTE, Role.OPERATOR) == 403
    assert _status(client, RETIRE, Role.OPERATOR) not in (401, 403)


def test_promotion_svc_records_the_stage(client: TestClient) -> None:
    assert _status(client, PROMOTE, Role.PROMOTION) not in (401, 403)
    assert _status(client, RETIRE, Role.PROMOTION) == 403


def test_the_gateway_may_create_and_retire_for_the_dashboard_but_not_promote(client: TestClient) -> None:
    assert _status(client, PROMOTE, Role.GATEWAY) == 403
    assert _status(client, RETIRE, Role.GATEWAY) not in (401, 403)
    assert _status(client, CREATE, Role.GATEWAY) not in (401, 403)


def test_reads_need_no_token(client: TestClient) -> None:
    assert client.get("/api/v1/strategies/s1").status_code not in (401, 403)
