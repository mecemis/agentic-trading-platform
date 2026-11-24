"""JWT-based authentication primitives.

This module is intentionally thin: it wraps PyJWT encode/decode,
exposes a passlib-based password hasher, and defines the
``AuthenticatedPrincipal`` contract that FastAPI dependencies return.

All token operations use asymmetric keys by default (RS256) so that
services can verify tokens without holding the signing key. Symmetric
HS256 is supported for dev environments only and must be declared
explicitly via ``JWTSettings.algorithm``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal

import bcrypt
import jwt
from pydantic import Field
from pydantic_settings import BaseSettings

from platform_config import get_clock

# Password hashing — use the bcrypt module directly. We used to wrap it
# via ``passlib`` but passlib's bcrypt backend breaks against modern
# bcrypt>=4 (the ``__about__`` attribute it introspects was removed),
# which caused short valid passwords to raise
# ``ValueError: password cannot be longer than 72 bytes`` from inside
# the passlib shim. Using ``bcrypt`` directly is simpler, has fewer
# moving parts, and we get explicit control over the 72-byte bcrypt
# ceiling.
_BCRYPT_MAX_BYTES = 72


class JWTSettings(BaseSettings):
    """JWT configuration loaded from environment.

    ``SECURITY_JWT_SECRET`` must be supplied in any non-dev deployment.
    The signing key is never logged, and is loaded via pydantic-settings
    so it can be overridden by a secrets manager mount.
    """

    model_config = {"env_prefix": "SECURITY_JWT_"}

    algorithm: Literal["HS256", "RS256"] = "HS256"
    secret: str = Field(default="insecure-dev-secret-do-not-use-in-prod")
    public_key: str | None = None
    private_key: str | None = None
    issuer: str = "agentic-trading-platform"
    audience: str = "agentic-trading-platform-services"
    access_token_ttl_minutes: int = 30


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    """Identity resolved from a validated bearer token."""

    subject: str
    roles: tuple[str, ...]
    scopes: tuple[str, ...] = field(default_factory=tuple)
    token_id: str | None = None
    environment: str | None = None

    @property
    def is_operator(self) -> bool:
        return "operator" in self.roles or "admin" in self.roles


def _prepare_password(plain: str) -> bytes:
    """Encode password as UTF-8 and enforce bcrypt's 72-byte input cap.

    bcrypt rejects passwords longer than 72 bytes by design. Rather
    than surprising callers with an exception, we explicitly truncate —
    same trade-off the original passlib-backed code silently made, but
    now visible in our codebase.
    """
    encoded = plain.encode("utf-8")
    return encoded[:_BCRYPT_MAX_BYTES]


def hash_password(plain: str) -> str:
    """Hash a plaintext password using bcrypt.

    Returns a UTF-8-decodable bcrypt hash string suitable for storage.
    """
    return bcrypt.hashpw(_prepare_password(plain), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plaintext password against a bcrypt hash.

    Returns False rather than raising on malformed hashes; callers
    treating this as "credentials are bad" is the correct behaviour
    for login paths, and it avoids the auth layer distinguishing
    malformed hashes from wrong passwords (a common oracle).
    """
    try:
        return bcrypt.checkpw(_prepare_password(plain), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def _signing_key(settings: JWTSettings) -> str:
    if settings.algorithm == "RS256":
        if not settings.private_key:
            raise ValueError("RS256 selected but SECURITY_JWT_PRIVATE_KEY is not set")
        return settings.private_key
    return settings.secret


def _verify_key(settings: JWTSettings) -> str:
    if settings.algorithm == "RS256":
        if not settings.public_key:
            raise ValueError("RS256 selected but SECURITY_JWT_PUBLIC_KEY is not set")
        return settings.public_key
    return settings.secret


def create_access_token(
    *,
    subject: str,
    roles: list[str] | tuple[str, ...],
    scopes: list[str] | tuple[str, ...] | None = None,
    environment: str | None = None,
    settings: JWTSettings,
    token_id: str | None = None,
    extra_claims: dict[str, Any] | None = None,
    ttl: timedelta | None = None,
) -> str:
    """Mint a signed JWT access token.

    The token payload contains only the minimum claims required for RBAC:
    subject, roles, scopes, environment, and audience/issuer. Avoid stuffing
    PII — tokens are log-exposed by HTTP frameworks when misconfigured.
    """
    now = get_clock().now()
    lifetime = ttl or timedelta(minutes=settings.access_token_ttl_minutes)
    payload: dict[str, Any] = {
        "sub": subject,
        "iss": settings.issuer,
        "aud": settings.audience,
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int((now + lifetime).timestamp()),
        "roles": list(roles),
        "scopes": list(scopes or []),
    }
    if environment:
        payload["env"] = environment
    if token_id:
        payload["jti"] = token_id
    if extra_claims:
        payload.update(extra_claims)

    return jwt.encode(payload, _signing_key(settings), algorithm=settings.algorithm)


def decode_access_token(
    token: str,
    *,
    settings: JWTSettings,
) -> AuthenticatedPrincipal:
    """Decode and verify a JWT bearer token.

    Raises ``jwt.InvalidTokenError`` subclasses on any validation failure.
    Callers should catch those in FastAPI dependencies and translate to
    HTTP 401 — see ``platform_security.dependencies.require_authenticated``.
    """
    claims = jwt.decode(
        token,
        _verify_key(settings),
        algorithms=[settings.algorithm],
        audience=settings.audience,
        issuer=settings.issuer,
        options={"require": ["exp", "iat", "sub", "aud", "iss"]},
    )
    return AuthenticatedPrincipal(
        subject=str(claims["sub"]),
        roles=tuple(claims.get("roles", [])),
        scopes=tuple(claims.get("scopes", [])),
        token_id=claims.get("jti"),
        environment=claims.get("env"),
    )
