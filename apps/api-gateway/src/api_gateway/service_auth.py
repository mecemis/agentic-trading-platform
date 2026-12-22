"""The gateway's own identity on downstream calls.

Downstream services enforce JWT scopes on their sensitive endpoints (risk
state, kill switch, risk overrides, paper reset). The gateway is a local
backend-for-frontend without a user login, so it signs its downstream
requests with a short-lived token it mints for itself (subject
``api-gateway``, role ``gateway``) using the shared ``SECURITY_JWT_*``
settings. Operator identity still reaches the audit trail through the
gateway's own ``audit.admin.*`` events.

Because the gateway does not authenticate its callers, anyone who can reach
it can use these permissions: keep it bound to localhost or a private
network.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

import httpx
from platform_security import JWTSettings, Role
from platform_security.service_token import DEFAULT_REFRESH_BEFORE, DEFAULT_TTL
from platform_security.service_token import ServiceTokenAuth as _ServiceTokenAuth

GATEWAY_SUBJECT = "api-gateway"


class ServiceTokenAuth(_ServiceTokenAuth):
    """The shared service token, under the gateway's subject and role."""

    def __init__(
        self,
        settings: JWTSettings,
        *,
        ttl: timedelta = DEFAULT_TTL,
        refresh_before: timedelta = DEFAULT_REFRESH_BEFORE,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        super().__init__(
            settings,
            subject=GATEWAY_SUBJECT,
            role=Role.GATEWAY,
            ttl=ttl,
            refresh_before=refresh_before,
            now=now,
        )


def build_downstream_client(settings: JWTSettings | None = None) -> httpx.AsyncClient:
    """The shared HTTP client every gateway route uses for downstream calls."""
    return httpx.AsyncClient(auth=ServiceTokenAuth(settings or JWTSettings()))
