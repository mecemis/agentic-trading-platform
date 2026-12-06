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

from collections.abc import Callable, Generator
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
from platform_security import JWTSettings, Role, create_access_token

from platform_config import get_clock

GATEWAY_SUBJECT = "api-gateway"
DEFAULT_TTL = timedelta(minutes=5)
DEFAULT_REFRESH_BEFORE = timedelta(seconds=60)


class ServiceTokenAuth(httpx.Auth):
    """Adds ``Authorization: Bearer <gateway token>`` unless one is already set."""

    def __init__(
        self,
        settings: JWTSettings,
        *,
        ttl: timedelta = DEFAULT_TTL,
        refresh_before: timedelta = DEFAULT_REFRESH_BEFORE,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if refresh_before >= ttl:
            raise ValueError("refresh_before must be shorter than ttl")
        self._settings = settings
        self._ttl = ttl
        self._refresh_before = refresh_before
        self._now = now if now is not None else (lambda: get_clock().now())
        self._token: str | None = None
        self._expires_at: datetime | None = None

    def _current_token(self) -> str:
        now = self._now()
        if self._token is None or self._expires_at is None or now >= self._expires_at - self._refresh_before:
            self._token = create_access_token(
                subject=GATEWAY_SUBJECT,
                roles=[Role.GATEWAY.value],
                settings=self._settings,
                token_id=uuid4().hex,
                ttl=self._ttl,
            )
            self._expires_at = now + self._ttl
        return self._token

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        if "Authorization" not in request.headers:
            request.headers["Authorization"] = f"Bearer {self._current_token()}"
        yield request


def build_downstream_client(settings: JWTSettings | None = None) -> httpx.AsyncClient:
    """The shared HTTP client every gateway route uses for downstream calls."""
    return httpx.AsyncClient(auth=ServiceTokenAuth(settings or JWTSettings()))
