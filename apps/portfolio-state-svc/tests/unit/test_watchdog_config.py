"""Tests for PortfolioStateSettings — watchdog field defaults."""

from __future__ import annotations

import pytest
from portfolio_state_svc.config import PortfolioStateSettings


@pytest.mark.unit
def test_watchdog_disabled_by_default() -> None:
    assert PortfolioStateSettings().watchdog_enabled is False


@pytest.mark.unit
@pytest.mark.parametrize(
    "field, expected",
    [
        ("watchdog_interval_seconds", 60),
        ("watchdog_max_position_age_hours", 168),
        ("watchdog_max_drawdown_pct", 15.0),
        ("watchdog_degraded_lookback_hours", 24),
        ("watchdog_auto_close_enabled", False),
        ("watchdog_risk_engine_url", "http://localhost:8006"),
        ("watchdog_risk_engine_timeout_seconds", 2.0),
    ],
)
def test_watchdog_default(field: str, expected: object) -> None:
    assert getattr(PortfolioStateSettings(), field) == expected


@pytest.mark.unit
def test_watchdog_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PORTFOLIO_WATCHDOG_ENABLED", "true")
    monkeypatch.setenv("PORTFOLIO_WATCHDOG_MAX_DRAWDOWN_PCT", "10.0")
    s = PortfolioStateSettings()
    assert s.watchdog_enabled is True
    assert s.watchdog_max_drawdown_pct == 10.0
