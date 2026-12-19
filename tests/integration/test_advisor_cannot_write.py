"""The 403 proof: the advisor's own token cannot change anything, whatever the model is talked into.

The advisor reaches services with a token minted by ``mint_viewer_token``. This
test mounts each service's real router, enumerates every write route (POST,
PUT, PATCH, DELETE) from the router itself, so a route added later is covered
without editing this file, and sends each one that token. Every write must be
refused with 403 before its handler runs (``NOT_WRITES`` lists, with reasons,
the POST routes that change nothing). A read with the same token must get
past auth, so a broken token or secret cannot make the test pass by itself.

strategy-registry-svc has no auth on its routes at all; its case is a strict
xfail that turns into a failure the day the service starts enforcing scopes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from advisor_agent.tools import mint_viewer_token
from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from platform_security import JWTSettings

pytestmark = pytest.mark.integration

SETTINGS = JWTSettings(secret="advisor-403-proof-secret-at-least-32-bytes", algorithm="HS256")
WRITES = {"POST", "PUT", "PATCH", "DELETE"}
#: POST routes that change nothing, each with the reason; anything else that is
#: a write must refuse the advisor's token.
NOT_WRITES = {
    # The synchronous risk gate: computes a verdict for an intent and changes no
    # risk state (it publishes an audit event). Unauthenticated by design, for
    # service-to-service calls on the private network.
    ("POST", "/api/v1/risk/evaluate"),
}


def _risk(app: FastAPI) -> list[APIRouter]:
    from risk_engine_svc.routes import build_router

    return [build_router(jwt_settings=SETTINGS, auth_required=True, app=app)]


def _paper(app: FastAPI) -> list[APIRouter]:
    from paper_execution_svc.routes import build_router

    return [build_router(jwt_settings=SETTINGS, auth_required=True)]


def _promotion(app: FastAPI) -> list[APIRouter]:
    from promotion_svc.routes import build_router

    return [build_router(store=MagicMock(), jwt_settings=SETTINGS, auth_required=True)]


def _registry(app: FastAPI) -> list[APIRouter]:
    from strategy_registry_svc.routes import family_defaults_router, router

    return [router, family_defaults_router]


Mount = Callable[[FastAPI], list[APIRouter]]

SERVICES: dict[str, tuple[Mount, str]] = {
    "risk-engine-svc": (_risk, "/api/v1/risk/state"),
    "paper-execution-svc": (_paper, "/api/v1/paper/summary"),
    "promotion-svc": (_promotion, "/api/v1/promotion/candidates"),
}


def _mounted(mount: Mount) -> tuple[TestClient, list[tuple[str, str]]]:
    """The service's routers on a bare app, and every write route they declare (path ids filled in)."""
    app = FastAPI()
    routers = mount(app)
    for router in routers:
        app.include_router(router)
    writes = [
        (method, re.sub(r"\{[^}]+\}", "x", route.path))
        for router in routers
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in sorted((route.methods or set()) & WRITES)
        if (method, route.path) not in NOT_WRITES
    ]
    return TestClient(app, raise_server_exceptions=False), writes


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {mint_viewer_token(SETTINGS, ttl=timedelta(minutes=5))}"}


@pytest.mark.parametrize("service", sorted(SERVICES))
def test_every_write_route_refuses_the_advisor_token(service: str) -> None:
    client, writes = _mounted(SERVICES[service][0])

    answers = {(m, p): client.request(m, p, json={}, headers=_headers()).status_code for m, p in writes}

    assert writes, f"{service} exposes no write route: the router did not mount"
    assert {route: code for route, code in answers.items() if code != 403} == {}


@pytest.mark.parametrize("service", sorted(SERVICES))
def test_the_same_token_still_reads(service: str) -> None:
    mount, read_path = SERVICES[service]

    client, _ = _mounted(mount)

    response = client.get(read_path, headers=_headers())

    assert response.status_code not in (401, 403)


def test_the_kill_switch_is_among_the_refused_routes() -> None:
    _, writes = _mounted(_risk)

    assert any("kill-switch" in path for _, path in writes)


@pytest.mark.xfail(strict=True, reason="strategy-registry-svc enforces no auth on its write routes yet")
def test_strategy_registry_refuses_the_advisor_token() -> None:
    client, writes = _mounted(_registry)

    codes = {client.request(m, p, json={}, headers=_headers()).status_code for m, p in writes}

    assert codes == {403}
