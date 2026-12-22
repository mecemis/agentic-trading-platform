"""Role-based access control definitions.

The RBAC model is intentionally simple: a fixed set of named Roles and
Permissions, with a static mapping from role to permissions. Adding a
new role or permission is a deliberate code change reviewed in PR —
not a runtime config toggle — to prevent privilege drift.
"""

from __future__ import annotations

from enum import StrEnum
from types import MappingProxyType


class Role(StrEnum):
    """Operator roles recognised by the platform."""

    VIEWER = "viewer"
    ANALYST = "analyst"
    OPERATOR = "operator"
    ADMIN = "admin"
    SERVICE = "service"
    #: The api-gateway's own identity on downstream calls. It has no user
    #: login, so it holds exactly what the dashboard can ask it to proxy.
    GATEWAY = "gateway"


class Permission(StrEnum):
    """Fine-grained permissions enforced at endpoint level."""

    # Read
    READ_DASHBOARD = "read:dashboard"
    READ_TRADES = "read:trades"
    READ_STRATEGIES = "read:strategies"
    READ_AUDIT = "read:audit"

    # Strategy lifecycle
    PROPOSE_STRATEGY = "write:strategy.propose"
    PROMOTE_STRATEGY = "write:strategy.promote"
    APPROVE_STRATEGY = "approve:strategy"
    RETIRE_STRATEGY = "write:strategy.retire"

    # Trading control (sensitive)
    #: Place an operator-initiated order. Sits with the other trading controls
    #: rather than the read tier: a manual order moves money, and once mainnet
    #: is armed it moves REAL money. It is deliberately NOT granted to viewers
    #: or analysts, who can see the book but must not move it.
    PLACE_MANUAL_ORDER = "control:manual_order"
    ACTIVATE_KILL_SWITCH = "control:kill_switch"
    OVERRIDE_RISK = "control:risk_override"
    ALLOCATE_CAPITAL = "control:capital"
    ADJUST_HEDGE = "control:hedge"

    # Market-data & backtest operations (operator tooling)
    RUN_BACKFILL = "ops:candle_backfill"
    RUN_BACKTEST = "ops:backtest"

    # Config and admin
    UPDATE_CONFIG = "write:config"
    MANAGE_USERS = "admin:users"

    # Inter-service
    PUBLISH_INTENT = "service:publish_intent"
    CONSUME_EVENTS = "service:consume_events"


_ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: frozenset(
        {
            Permission.READ_DASHBOARD,
            Permission.READ_TRADES,
            Permission.READ_STRATEGIES,
        }
    ),
    Role.ANALYST: frozenset(
        {
            Permission.READ_DASHBOARD,
            Permission.READ_TRADES,
            Permission.READ_STRATEGIES,
            Permission.READ_AUDIT,
            Permission.PROPOSE_STRATEGY,
            # Analysts may run ad-hoc backtests (analysis, moves no money).
            Permission.RUN_BACKTEST,
        }
    ),
    Role.OPERATOR: frozenset(
        {
            Permission.READ_DASHBOARD,
            Permission.READ_TRADES,
            Permission.READ_STRATEGIES,
            Permission.READ_AUDIT,
            Permission.PROPOSE_STRATEGY,
            Permission.PROMOTE_STRATEGY,
            # Candle backfill writes to the DB → operator tier.
            Permission.RUN_BACKFILL,
            Permission.RUN_BACKTEST,
            Permission.APPROVE_STRATEGY,
            Permission.RETIRE_STRATEGY,
            Permission.PLACE_MANUAL_ORDER,
            Permission.ACTIVATE_KILL_SWITCH,
            Permission.ALLOCATE_CAPITAL,
            Permission.ADJUST_HEDGE,
        }
    ),
    Role.ADMIN: frozenset({p for p in Permission}),
    Role.SERVICE: frozenset(
        {
            Permission.PUBLISH_INTENT,
            Permission.CONSUME_EVENTS,
        }
    ),
    # Reads behind the dashboard plus the operator controls it proxies (kill
    # switch, risk overrides, paper reset, backfill/backtest jobs, creating a
    # strategy at proposed from a family template, retiring one). Nothing that
    # changes users or config, or promotes or approves a strategy: the gateway
    # authenticates no caller, and approval belongs to an operator token
    # against promotion-svc, which enforces the stage order and the gates.
    # PROPOSE also allows a registry update, but the registry fixes what a
    # strategy trades once it leaves proposed.
    Role.GATEWAY: frozenset(
        {
            Permission.READ_DASHBOARD,
            Permission.READ_TRADES,
            Permission.READ_STRATEGIES,
            Permission.READ_AUDIT,
            Permission.ACTIVATE_KILL_SWITCH,
            Permission.OVERRIDE_RISK,
            Permission.RUN_BACKFILL,
            Permission.RUN_BACKTEST,
            Permission.RETIRE_STRATEGY,
            Permission.PROPOSE_STRATEGY,
        }
    ),
}

#: Immutable public view of the role→permission mapping.
ROLE_PERMISSIONS = MappingProxyType(_ROLE_PERMISSIONS)


def has_permission(roles: tuple[str, ...], permission: Permission) -> bool:
    """Return True if any of ``roles`` grants ``permission``.

    Unknown role strings are ignored silently — they simply cannot grant
    permissions. This keeps forward-compatibility when tokens include
    experimental roles not yet recognised by a service.
    """
    for role_str in roles:
        try:
            role = Role(role_str)
        except ValueError:
            continue
        if permission in _ROLE_PERMISSIONS.get(role, frozenset()):
            return True
    return False
