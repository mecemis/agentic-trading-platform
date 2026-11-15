"""FastAPI dependency helpers for authentication and authorization.

Usage::

    from fastapi import Depends, FastAPI
    from platform_security import (
        AuthenticatedPrincipal,
        JWTSettings,
        Permission,
        require_authenticated,
        require_scopes,
    )

    settings = JWTSettings()

    @app.post("/admin/kill-switch")
    async def activate(
        principal: AuthenticatedPrincipal = Depends(
            require_scopes(Permission.ACTIVATE_KILL_SWITCH, settings=settings)
        ),
    ): ...

Dependencies never raise generic exceptions — they always translate to a
proper ``HTTPException`` so the FastAPI error pipeline formats the
response consistently.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from platform_security.auth import (
    AuthenticatedPrincipal,
    JWTSettings,
    decode_access_token,
)
from platform_security.rbac import Permission, Role, has_permission

_bearer = HTTPBearer(auto_error=False)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _forbidden(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def require_authenticated(
    settings: JWTSettings,
) -> Callable[..., Coroutine[Any, Any, AuthenticatedPrincipal]]:
    """Return a FastAPI dependency that resolves the current principal."""

    async def _dep(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    ) -> AuthenticatedPrincipal:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise _unauthorized("Missing bearer token")
        try:
            principal = decode_access_token(credentials.credentials, settings=settings)
        except jwt.ExpiredSignatureError as e:
            raise _unauthorized("Token expired") from e
        except jwt.InvalidTokenError as e:
            raise _unauthorized(f"Invalid token: {e}") from e

        # Stash on request.state so downstream code (middleware, audit
        # helpers) can pick up the principal without re-decoding.
        request.state.principal = principal
        return principal

    return _dep


def require_role(
    *allowed: Role,
    settings: JWTSettings,
) -> Callable[..., Coroutine[Any, Any, AuthenticatedPrincipal]]:
    """Require that the caller holds at least one of ``allowed`` roles."""
    allowed_values = {r.value for r in allowed}
    auth_dep = require_authenticated(settings)

    async def _dep(
        principal: AuthenticatedPrincipal = Depends(auth_dep),
    ) -> AuthenticatedPrincipal:
        if not allowed_values.intersection(principal.roles):
            raise _forbidden(f"Requires one of roles: {sorted(allowed_values)}")
        return principal

    return _dep


def require_scopes(
    *required: Permission,
    settings: JWTSettings,
) -> Callable[..., Coroutine[Any, Any, AuthenticatedPrincipal]]:
    """Require that the caller's roles grant all ``required`` permissions.

    Unlike ``require_role``, this checks the RBAC mapping — so an
    ``admin`` token satisfies any permission, and service tokens with
    narrow scopes cannot impersonate operators.
    """
    auth_dep = require_authenticated(settings)

    async def _dep(
        principal: AuthenticatedPrincipal = Depends(auth_dep),
    ) -> AuthenticatedPrincipal:
        missing = [p.value for p in required if not has_permission(principal.roles, p)]
        if missing:
            raise _forbidden(f"Missing permissions: {missing}")
        return principal

    return _dep
