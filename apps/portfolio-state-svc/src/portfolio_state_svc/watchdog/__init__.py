"""Watchdog package — alert-only MVP.

Periodically scans portfolio.positions for stale, drawdown-breached, or
degraded-strategy violations. Emits structured logs + Prom counters.
NEVER closes positions. The follow-up PR-B will wire close-intent
emission through risk-engine; this MVP is observation-only.
"""

from portfolio_state_svc.watchdog.detector import (
    DetectorSettings,
    detect_violations,
)
from portfolio_state_svc.watchdog.models import (
    CloseAttempt,
    CloseOutcome,
    OpenPositionView,
    TickSummary,
    Violation,
)
from portfolio_state_svc.watchdog.readers import (
    degraded_strategies,
    open_positions,
)
from portfolio_state_svc.watchdog.scheduler import (
    WatchdogDeps,
    check_once,
    run_forever,
)

__all__ = [
    "CloseAttempt",
    "CloseOutcome",
    "DetectorSettings",
    "OpenPositionView",
    "TickSummary",
    "Violation",
    "WatchdogDeps",
    "check_once",
    "degraded_strategies",
    "detect_violations",
    "open_positions",
    "run_forever",
]
