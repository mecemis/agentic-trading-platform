"""The gateway's own identity on downstream calls.

Downstream services enforce JWT scopes (risk state, kill switch, risk
overrides). The gateway has no user login, so every downstream request it
makes carries a short-lived token it mints for itself: subject
``api-gateway``, role ``gateway``. The token is cached and re-minted shortly
before it expires.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from api_gateway.service_auth import GATEWAY_SUBJECT, ServiceTokenAuth, build_downstream_client
from platform_security import JWTSettings, Permission, Role, decode_access_token, has_permission

pytestmark = pytest.mark.unit

SETTINGS = JWTSettings(secret="test-secret-for-gateway-auth-32-bytes")


class _Now:
    def __init__(self) -> None:
        self.value = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.value


def _recording_client(auth: httpx.Auth) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), auth=auth), seen


def _bearer(request: httpx.Request) -> str:
    scheme, _, token = request.headers["Authorization"].partition(" ")
    assert scheme == "Bearer"
    return token


@pytest.mark.asyncio
async def test_downstream_requests_carry_a_gateway_token() -> None:
    client, seen = _recording_client(ServiceTokenAuth(SETTINGS))

    await client.get("http://risk-engine.test/api/v1/risk/state")

    principal = decode_access_token(_bearer(seen[0]), settings=SETTINGS)
    assert principal.subject == GATEWAY_SUBJECT
    assert principal.roles == (Role.GATEWAY.value,)
    assert has_permission(principal.roles, Permission.OVERRIDE_RISK)


@pytest.mark.asyncio
async def test_token_is_reused_until_close_to_expiry() -> None:
    now = _Now()
    auth = ServiceTokenAuth(SETTINGS, ttl=timedelta(minutes=5), refresh_before=timedelta(minutes=1), now=now)
    client, seen = _recording_client(auth)

    await client.get("http://svc.test/a")
    now.value += timedelta(minutes=3)
    await client.get("http://svc.test/b")
    now.value += timedelta(minutes=1, seconds=1)  # inside the refresh window
    await client.get("http://svc.test/c")

    tokens = [_bearer(r) for r in seen]
    assert tokens[0] == tokens[1]
    assert tokens[2] != tokens[1]


@pytest.mark.asyncio
async def test_an_explicit_authorization_header_is_left_alone() -> None:
    client, seen = _recording_client(ServiceTokenAuth(SETTINGS))

    await client.get("http://svc.test/a", headers={"Authorization": "Bearer caller-token"})

    assert seen[0].headers["Authorization"] == "Bearer caller-token"


def test_refresh_window_must_be_shorter_than_ttl() -> None:
    with pytest.raises(ValueError):
        ServiceTokenAuth(SETTINGS, ttl=timedelta(minutes=1), refresh_before=timedelta(minutes=1))


@pytest.mark.asyncio
async def test_downstream_client_is_built_with_the_gateway_identity() -> None:
    async with build_downstream_client(SETTINGS) as client:
        assert isinstance(client.auth, ServiceTokenAuth)
