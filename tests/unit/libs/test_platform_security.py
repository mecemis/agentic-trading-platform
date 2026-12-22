"""Unit tests for platform-security (auth, RBAC, rate limiting)."""

from __future__ import annotations

import jwt
import pytest
from platform_security import (
    InMemoryRateLimiter,
    JWTSettings,
    Permission,
    RateLimitExceeded,
    Role,
    create_access_token,
    decode_access_token,
    has_permission,
    hash_password,
    verify_password,
)
from platform_security.audit import build_audit_entry


@pytest.fixture
def settings() -> JWTSettings:
    return JWTSettings(algorithm="HS256", secret="test-secret-12345", issuer="test", audience="test-aud")


class TestPasswords:
    def test_hash_verify_roundtrip(self) -> None:
        h = hash_password("correct horse battery staple")
        assert verify_password("correct horse battery staple", h)
        assert not verify_password("wrong", h)


class TestJWT:
    def test_encode_decode_roundtrip(self, settings: JWTSettings) -> None:
        token = create_access_token(
            subject="user-1",
            roles=[Role.OPERATOR.value],
            scopes=[Permission.ACTIVATE_KILL_SWITCH.value],
            settings=settings,
        )
        principal = decode_access_token(token, settings=settings)
        assert principal.subject == "user-1"
        assert Role.OPERATOR.value in principal.roles
        assert principal.is_operator

    def test_expired_token_rejected(self, settings: JWTSettings) -> None:
        from datetime import timedelta

        token = create_access_token(
            subject="u",
            roles=["viewer"],
            settings=settings,
            ttl=timedelta(seconds=-1),
        )
        with pytest.raises(jwt.ExpiredSignatureError):
            decode_access_token(token, settings=settings)

    def test_wrong_audience_rejected(self, settings: JWTSettings) -> None:
        token = create_access_token(subject="u", roles=["viewer"], settings=settings)
        bad = JWTSettings(algorithm="HS256", secret="test-secret-12345", issuer="test", audience="other")
        with pytest.raises(jwt.InvalidTokenError):
            decode_access_token(token, settings=bad)


class TestRBAC:
    def test_admin_has_all_permissions(self) -> None:
        for p in Permission:
            assert has_permission((Role.ADMIN.value,), p)

    def test_viewer_cannot_activate_kill_switch(self) -> None:
        assert not has_permission((Role.VIEWER.value,), Permission.ACTIVATE_KILL_SWITCH)

    def test_operator_can_promote_strategy(self) -> None:
        assert has_permission((Role.OPERATOR.value,), Permission.PROMOTE_STRATEGY)

    def test_gateway_holds_exactly_what_it_proxies(self) -> None:
        # The gateway forwards the dashboard's reads and operator controls.
        proxied = {
            Permission.READ_DASHBOARD,
            Permission.READ_TRADES,
            Permission.READ_STRATEGIES,
            Permission.READ_AUDIT,
            Permission.ACTIVATE_KILL_SWITCH,
            Permission.OVERRIDE_RISK,
            Permission.RUN_BACKFILL,
            Permission.RUN_BACKTEST,
            # retiring a strategy in strategy-registry-svc
            Permission.RETIRE_STRATEGY,
            # creating a strategy at proposed from a family template; the
            # registry fixes its parameters once it leaves proposed
            Permission.PROPOSE_STRATEGY,
            # advancing and approving through promotion-svc, which runs the
            # gates on evidence it reads itself and alone records the stage
            Permission.PROMOTE_STRATEGY,
            Permission.APPROVE_STRATEGY,
        }
        granted = {p for p in Permission if has_permission((Role.GATEWAY.value,), p)}
        assert granted == proxied

    def test_gateway_cannot_manage_users_config_or_record_a_stage(self) -> None:
        # The gateway does not authenticate its callers, so the registry's
        # ungated stage write must not be reachable through it.
        for p in (
            Permission.MANAGE_USERS,
            Permission.UPDATE_CONFIG,
            Permission.RECORD_STAGE,
            Permission.PLACE_MANUAL_ORDER,
            Permission.PUBLISH_INTENT,
        ):
            assert not has_permission((Role.GATEWAY.value,), p)

    def test_only_promotion_svc_records_a_stage(self) -> None:
        # The registry's stage is written after the gates pass, by promotion-svc.
        granted = {p for p in Permission if has_permission((Role.PROMOTION.value,), p)}
        assert granted == {Permission.READ_STRATEGIES, Permission.RECORD_STAGE}
        for role in (Role.VIEWER, Role.ANALYST, Role.OPERATOR, Role.SERVICE, Role.GATEWAY):
            assert not has_permission((role.value,), Permission.RECORD_STAGE), role

    def test_service_token_cannot_activate_kill_switch(self) -> None:
        assert not has_permission((Role.SERVICE.value,), Permission.ACTIVATE_KILL_SWITCH)

    def test_unknown_role_ignored(self) -> None:
        assert not has_permission(("bogus",), Permission.READ_DASHBOARD)


class TestRateLimiter:
    def test_under_limit_passes(self) -> None:
        rl = InMemoryRateLimiter(limit=3, window_seconds=60.0)
        rl.check("a")
        rl.check("a")
        rl.check("a")

    def test_over_limit_raises(self) -> None:
        rl = InMemoryRateLimiter(limit=2, window_seconds=60.0)
        rl.check("a")
        rl.check("a")
        with pytest.raises(RateLimitExceeded):
            rl.check("a")

    def test_separate_keys_independent(self) -> None:
        rl = InMemoryRateLimiter(limit=1, window_seconds=60.0)
        rl.check("a")
        rl.check("b")  # different key must not be limited


class TestAuditBuilder:
    def test_entry_has_uuid_and_timestamp(self) -> None:
        entry = build_audit_entry(
            service="api-gateway",
            action="kill_switch.activate",
            actor="ops@example.com",
            target="global",
            reason="exchange outage",
            before={"active": False},
            after={"active": True},
        )
        assert entry.event_id
        assert entry.timestamp
        assert entry.action == "kill_switch.activate"
        assert entry.before == {"active": False}
        assert entry.after == {"active": True}
