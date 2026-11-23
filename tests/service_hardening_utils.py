"""Shared helpers for Tier-2 service hardening tests.

Each hardened service test mints JWTs via these helpers so the tests
stay consistent: one token per role, one settings instance, the same
canonical assertions. If the contract changes (e.g. a new scope field),
update it here and every service test picks it up for free.
"""

from __future__ import annotations

from platform_security import JWTSettings, Role, create_access_token


def get_test_jwt_settings() -> JWTSettings:
    """Return JWT settings with a deterministic dev secret."""
    return JWTSettings(
        secret="test-secret-for-hardening-suite-32bytes",
        algorithm="HS256",
    )


def mint_token(*, subject: str, roles: list[Role]) -> str:
    """Mint a bearer token for a caller with ``roles``."""
    return create_access_token(
        subject=subject,
        roles=[r.value for r in roles],
        settings=get_test_jwt_settings(),
    )


def bearer(*, subject: str, roles: list[Role]) -> dict[str, str]:
    """Return an Authorization header dict for use in TestClient calls."""
    return {"Authorization": f"Bearer {mint_token(subject=subject, roles=roles)}"}
