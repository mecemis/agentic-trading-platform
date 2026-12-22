"""A service's own identity on calls to other services.

A service with no user login signs its downstream requests with a short-lived
token it mints for itself, under its own subject and role. The gateway and
promotion-svc both use this; each holds only its role's permissions.
"""

from __future__ import annotations

import httpx
import pytest
from platform_security import JWTSettings, Permission, Role, decode_access_token, has_permission
from platform_security.service_token import ServiceTokenAuth

pytestmark = pytest.mark.unit

SETTINGS = JWTSettings(secret="test-secret-for-service-token-32-bytes")


async def _token_sent(auth: httpx.Auth) -> str:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), auth=auth) as client:
        await client.get("http://svc/x")
    return seen[0].headers["Authorization"].removeprefix("Bearer ")


@pytest.mark.asyncio
async def test_the_token_carries_the_services_own_subject_and_role() -> None:
    token = await _token_sent(ServiceTokenAuth(SETTINGS, subject="promotion-svc", role=Role.PROMOTION))

    principal = decode_access_token(token, settings=SETTINGS)
    assert principal.subject == "promotion-svc"
    assert principal.roles == (Role.PROMOTION.value,)
    assert has_permission(principal.roles, Permission.RECORD_STAGE)
    assert not has_permission(principal.roles, Permission.APPROVE_STRATEGY)


@pytest.mark.asyncio
async def test_an_explicit_authorization_header_is_kept() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    auth = ServiceTokenAuth(SETTINGS, subject="promotion-svc", role=Role.PROMOTION)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), auth=auth) as client:
        await client.get("http://svc/x", headers={"Authorization": "Bearer caller"})
    assert seen[0].headers["Authorization"] == "Bearer caller"
