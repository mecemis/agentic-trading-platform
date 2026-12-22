"""A service's own identity on calls to other services.

A service without a user login (the api-gateway, promotion-svc) signs its
downstream requests with a short-lived token it mints for itself, under its
own subject and role, using the shared ``SECURITY_JWT_*`` settings. The token
is cached and minted again shortly before it expires.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from datetime import datetime, timedelta
from uuid import uuid4

import httpx

from platform_config import get_clock
from platform_security.auth import JWTSettings, create_access_token
from platform_security.rbac import Role

DEFAULT_TTL = timedelta(minutes=5)
DEFAULT_REFRESH_BEFORE = timedelta(seconds=60)


class ServiceTokenAuth(httpx.Auth):
    """Adds ``Authorization: Bearer <service token>`` unless one is already set."""

    def __init__(
        self,
        settings: JWTSettings,
        *,
        subject: str,
        role: Role,
        ttl: timedelta = DEFAULT_TTL,
        refresh_before: timedelta = DEFAULT_REFRESH_BEFORE,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if refresh_before >= ttl:
            raise ValueError("refresh_before must be shorter than ttl")
        self._settings = settings
        self._subject = subject
        self._role = role
        self._ttl = ttl
        self._refresh_before = refresh_before
        self._now = now if now is not None else (lambda: get_clock().now())
        self._token: str | None = None
        self._expires_at: datetime | None = None

    def _current_token(self) -> str:
        now = self._now()
        if self._token is None or self._expires_at is None or now >= self._expires_at - self._refresh_before:
            self._token = create_access_token(
                subject=self._subject,
                roles=[self._role.value],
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
