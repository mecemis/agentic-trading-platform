"""Platform security: auth, RBAC, API keys, audit helpers.

All functions and classes here are designed to be imported by FastAPI services
and wired up via dependency injection. Nothing in this module performs I/O
at import time — keep it safe to import from anywhere.
"""

from platform_security.audit import AuditEntry, AuditLogger, build_audit_entry
from platform_security.auth import (
    AuthenticatedPrincipal,
    JWTSettings,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from platform_security.dependencies import (
    require_authenticated,
    require_role,
    require_scopes,
)
from platform_security.rate_limit import (
    InMemoryRateLimiter,
    RateLimitExceeded,
    RedisRateLimiter,
)
from platform_security.rbac import Permission, Role, has_permission

__all__ = [
    "AuditEntry",
    "AuditLogger",
    "AuthenticatedPrincipal",
    "InMemoryRateLimiter",
    "JWTSettings",
    "Permission",
    "RateLimitExceeded",
    "RedisRateLimiter",
    "Role",
    "build_audit_entry",
    "create_access_token",
    "decode_access_token",
    "has_permission",
    "hash_password",
    "require_authenticated",
    "require_role",
    "require_scopes",
    "verify_password",
]
