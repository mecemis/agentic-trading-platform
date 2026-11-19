"""Which violations a tick is allowed to ACT on, as opposed to alert on.

There are two close gates and the difference is the point of this module:

* ``watchdog_auto_close_enabled`` is the blanket switch — every rule.
* ``watchdog_protective_close_enabled`` is the narrow one — only the two rules
  that enforce an exit the position was deliberately opened with.

Conflating them is expensive in a specific way: turning the blanket switch on
so that stop-losses are honoured also makes "open longer than
watchdog_max_position_age_hours" a reason to flatten, which on a real book
closes profitable positions no stop was ever near.
"""

from datetime import UTC, datetime

import pytest
from portfolio_state_svc.config import PortfolioStateSettings
from portfolio_state_svc.watchdog.models import Violation
from portfolio_state_svc.watchdog.scheduler import _is_closable

PROTECTIVE = ("barrier_breach", "trailing_stop_breach")
DEFENSIVE = ("stale_position", "drawdown_breach", "degraded_strategy", "cumulative_loss")


def _violation(kind: str) -> Violation:
    return Violation(
        environment="paper",
        venue="binance-global-perp",
        symbol="BTC-USDT",
        strategy_id="manual",
        violation_kind=kind,
        detected_at=datetime(2026, 8, 22, tzinfo=UTC),
        quantity=1.0,
        avg_entry_price=100.0,
        current_unrealized_pnl=0.0,
        detail={},
    )


def _settings(*, blanket: bool, protective: bool) -> PortfolioStateSettings:
    return PortfolioStateSettings(
        watchdog_auto_close_enabled=blanket,
        watchdog_protective_close_enabled=protective,
    )


@pytest.mark.parametrize("kind", PROTECTIVE + DEFENSIVE)
def test_both_gates_off_closes_nothing(kind: str) -> None:
    """Today's shipped default: the watchdog alerts and never acts."""
    assert not _is_closable(_violation(kind), settings=_settings(blanket=False, protective=False))


@pytest.mark.parametrize("kind", PROTECTIVE)
def test_protective_gate_acts_on_protective_exits(kind: str) -> None:
    assert _is_closable(_violation(kind), settings=_settings(blanket=False, protective=True))


@pytest.mark.parametrize("kind", DEFENSIVE)
def test_protective_gate_leaves_defensive_rules_alert_only(kind: str) -> None:
    """The narrow gate must not smuggle in the age / drawdown / degraded rules."""
    assert not _is_closable(_violation(kind), settings=_settings(blanket=False, protective=True))


@pytest.mark.parametrize("kind", PROTECTIVE + DEFENSIVE)
def test_blanket_gate_still_covers_every_rule(kind: str) -> None:
    assert _is_closable(_violation(kind), settings=_settings(blanket=True, protective=False))


def test_protective_close_defaults_off() -> None:
    """Opt-in, like every other close gate on this service."""
    settings = PortfolioStateSettings()
    assert settings.watchdog_protective_close_enabled is False
    assert settings.watchdog_auto_close_enabled is False
