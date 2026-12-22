"""Tests for individual risk check functions.

Each check is a pure function — no I/O, no side effects. We test every
check independently with boundary conditions and edge cases.
"""

from __future__ import annotations

from datetime import UTC
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from risk_engine_svc.checks import (
    check_disabled_symbol,
    check_exchange_health,
    check_gross_exposure,
    check_kill_switch,
    check_maintenance_mode,
    check_max_concurrent_positions,
    check_max_daily_loss,
    check_max_drawdown,
    check_max_notional,
    check_max_position_size,
    check_net_exposure,
    check_stale_data,
)
from risk_engine_svc.config import RiskEngineSettings

from platform_config.clock import SimulationClock, set_clock
from platform_risk.contracts import RiskRequest

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_state(**overrides) -> MagicMock:
    """Create a mock RiskState with sensible defaults."""
    defaults = {
        "kill_switch_active": False,
        "kill_switch_reason": None,
        "maintenance_mode": False,
        "disabled_symbols": [],
        "daily_pnl": 0.0,
        "peak_equity": 100_000.0,
        "current_drawdown_pct": 0.0,
        "open_position_count": 0,
        "gross_exposure": 0.0,
        "net_exposure": 0.0,
    }
    defaults.update(overrides)
    state = MagicMock()
    for k, v in defaults.items():
        setattr(state, k, v)
    return state


def _make_request(**overrides) -> RiskRequest:
    """Create a RiskRequest with sensible defaults."""
    defaults = {
        "symbol": "BTCUSDT",
        "direction": "long",
        "strategy_id": "example-momentum-v1",
        "strategy_version": "1.0.0",
        "quantity": "0.1",
        "notional_value": "6500",
        "environment": "paper",
        "trace_id": "test-trace-001",
    }
    defaults.update(overrides)
    return RiskRequest(**defaults)


def _make_config(**overrides) -> RiskEngineSettings:
    """Create a RiskEngineSettings with defaults."""
    defaults = {
        "max_position_pct": 10.0,
        "max_notional": 50_000.0,
        "max_daily_loss_pct": 5.0,
        "max_drawdown_pct": 15.0,
        "max_concurrent_positions": 20,
        "stale_data_threshold_s": 60,
        "max_gross_exposure_pct": 200.0,
        "max_net_exposure_pct": 100.0,
        "global_risk_multiplier": 1.0,
    }
    defaults.update(overrides)

    class TestSettings(RiskEngineSettings):
        model_config = {"env_prefix": "TEST_RISK_"}

    return TestSettings(**defaults)


# ===================================================================
# Tier 1 checks
# ===================================================================


class TestCheckKillSwitch:
    """Tests for check_kill_switch.

    Both ``check_kill_switch`` and ``check_maintenance_mode`` were updated
    in #142 / runbook 2026-05-09 to take ``(request, state)`` instead of
    ``(state,)`` so they can let close-intents through while blocking
    new-position opens. The tests below exercise both axes: a regular
    ``buy`` intent (the legacy "blocked when active" contract) AND the
    new close-intent bypass.
    """

    @pytest.mark.unit
    def test_passes_when_inactive(self) -> None:
        request = _make_request()
        state = _make_state(kill_switch_active=False)
        result = check_kill_switch(request, state)
        assert result.passed is True
        assert result.check_name == "kill_switch"

    @pytest.mark.unit
    def test_fails_when_active(self) -> None:
        request = _make_request(direction="long")
        state = _make_state(kill_switch_active=True, kill_switch_reason="Manual halt")
        result = check_kill_switch(request, state)
        assert result.passed is False
        assert "Manual halt" in (result.reason or "")

    @pytest.mark.unit
    def test_fails_when_active_no_reason(self) -> None:
        request = _make_request(direction="long")
        state = _make_state(kill_switch_active=True, kill_switch_reason=None)
        result = check_kill_switch(request, state)
        assert result.passed is False
        assert "no reason provided" in (result.reason or "")

    @pytest.mark.unit
    def test_passes_for_close_long_when_active(self) -> None:
        """Close-intent bypass: kill switch active should NOT block a
        risk-reducing close — see runbook 2026-05-09 (SOL-USDT
        watchdog auto-close was rejected by stale kill-switch)."""
        request = _make_request(direction="close_long")
        state = _make_state(kill_switch_active=True, kill_switch_reason="Manual halt")
        result = check_kill_switch(request, state)
        assert result.passed is True

    @pytest.mark.unit
    def test_passes_for_close_short_when_active(self) -> None:
        request = _make_request(direction="close_short")
        state = _make_state(kill_switch_active=True, kill_switch_reason="Manual halt")
        result = check_kill_switch(request, state)
        assert result.passed is True


class TestCheckMaintenanceMode:
    """Tests for check_maintenance_mode."""

    @pytest.mark.unit
    def test_passes_when_not_maintenance(self) -> None:
        request = _make_request()
        state = _make_state(maintenance_mode=False)
        result = check_maintenance_mode(request, state)
        assert result.passed is True

    @pytest.mark.unit
    def test_fails_when_maintenance(self) -> None:
        request = _make_request(direction="long")
        state = _make_state(maintenance_mode=True)
        result = check_maintenance_mode(request, state)
        assert result.passed is False
        assert "Maintenance" in (result.reason or "")

    @pytest.mark.unit
    def test_passes_for_close_long_in_maintenance(self) -> None:
        """Close-intent bypass: maintenance mode allows wind-down closes."""
        request = _make_request(direction="close_long")
        state = _make_state(maintenance_mode=True)
        result = check_maintenance_mode(request, state)
        assert result.passed is True

    @pytest.mark.unit
    def test_passes_for_close_short_in_maintenance(self) -> None:
        request = _make_request(direction="close_short")
        state = _make_state(maintenance_mode=True)
        result = check_maintenance_mode(request, state)
        assert result.passed is True


class TestCheckDisabledSymbol:
    """Tests for check_disabled_symbol."""

    @pytest.mark.unit
    def test_passes_when_symbol_not_disabled(self) -> None:
        request = _make_request(symbol="BTCUSDT")
        state = _make_state(disabled_symbols=["ETHUSDT", "SOLUSDT"])
        result = check_disabled_symbol(request, state)
        assert result.passed is True

    @pytest.mark.unit
    def test_fails_when_symbol_disabled(self) -> None:
        request = _make_request(symbol="BTCUSDT")
        state = _make_state(disabled_symbols=["BTCUSDT"])
        result = check_disabled_symbol(request, state)
        assert result.passed is False
        assert "BTCUSDT" in (result.reason or "")

    @pytest.mark.unit
    def test_passes_when_disabled_list_empty(self) -> None:
        request = _make_request(symbol="BTCUSDT")
        state = _make_state(disabled_symbols=[])
        result = check_disabled_symbol(request, state)
        assert result.passed is True

    @pytest.mark.unit
    def test_passes_when_disabled_list_none(self) -> None:
        request = _make_request(symbol="BTCUSDT")
        state = _make_state(disabled_symbols=None)
        result = check_disabled_symbol(request, state)
        assert result.passed is True


class TestCheckMaxNotional:
    """Tests for check_max_notional."""

    @pytest.mark.unit
    def test_passes_below_limit(self) -> None:
        request = _make_request(notional_value="10000")
        config = _make_config(max_notional=50_000)
        result = check_max_notional(request, config)
        assert result.passed is True

    @pytest.mark.unit
    def test_fails_above_limit(self) -> None:
        request = _make_request(notional_value="60000")
        config = _make_config(max_notional=50_000)
        result = check_max_notional(request, config)
        assert result.passed is False

    @pytest.mark.unit
    def test_passes_at_exact_limit(self) -> None:
        request = _make_request(notional_value="50000")
        config = _make_config(max_notional=50_000)
        result = check_max_notional(request, config)
        assert result.passed is True


class TestCheckMaxPositionSize:
    """Tests for check_max_position_size."""

    @pytest.mark.unit
    def test_passes_small_position(self) -> None:
        request = _make_request(notional_value="1000")
        config = _make_config(max_position_pct=10.0, max_notional=50_000)
        result = check_max_position_size(request, _make_state(), config)
        assert result.passed is True

    @pytest.mark.unit
    def test_the_limit_is_a_share_of_equity_not_of_max_notional(self) -> None:
        # 10% of a 100k book is $10,000, whatever the $50,000 trade cap.
        config = _make_config(max_position_pct=10.0, max_notional=50_000)
        state = _make_state(peak_equity=100_000.0)
        at_limit = check_max_position_size(_make_request(notional_value="10000"), state, config)
        over = check_max_position_size(_make_request(notional_value="10000.01"), state, config)
        assert at_limit.passed is True
        assert at_limit.threshold_value == pytest.approx(10_000.0)
        assert over.passed is False
        assert "10.0% of $100,000 equity" in (over.reason or "")

    @pytest.mark.unit
    def test_the_risk_multiplier_scales_the_limit_once(self) -> None:
        config = _make_config(max_position_pct=10.0, global_risk_multiplier=0.5)
        state = _make_state(peak_equity=100_000.0)
        result = check_max_position_size(_make_request(notional_value="5001"), state, config)
        assert result.passed is False
        assert result.threshold_value == pytest.approx(5_000.0)
        assert check_max_position_size(_make_request(notional_value="5000"), state, config).passed is True

    @pytest.mark.unit
    def test_fails_closed_while_equity_is_unknown(self) -> None:
        state = _make_state(peak_equity=0.0)
        result = check_max_position_size(_make_request(notional_value="100"), state, _make_config())
        assert result.passed is False
        assert "equity not yet known" in (result.reason or "")


class TestCheckMaxDailyLoss:
    """Tests for check_max_daily_loss.

    The limit is a percentage of equity (peak equity from the drawdown
    tracker), so 5 % of a 100k book is a $5,000 loss, not $5.
    """

    @pytest.mark.unit
    def test_passes_when_profitable(self) -> None:
        state = _make_state(daily_pnl=500.0)
        config = _make_config(max_daily_loss_pct=5.0)
        result = check_max_daily_loss(state, config)
        assert result.passed is True

    @pytest.mark.unit
    def test_pct_limit_scales_with_equity(self) -> None:
        state = _make_state(daily_pnl=-3_000.0, peak_equity=100_000.0)
        config = _make_config(max_daily_loss_pct=5.0)
        result = check_max_daily_loss(state, config)
        assert result.passed is True
        assert result.current_value == pytest.approx(-3_000.0)
        assert result.threshold_value == pytest.approx(-5_000.0)

    @pytest.mark.unit
    def test_small_loss_is_not_read_as_percent(self) -> None:
        # $10 of a 100k book is 0.01 %; the old code treated 5 as $5 and rejected.
        state = _make_state(daily_pnl=-10.0, peak_equity=100_000.0)
        config = _make_config(max_daily_loss_pct=5.0)
        result = check_max_daily_loss(state, config)
        assert result.passed is True

    @pytest.mark.unit
    def test_fails_beyond_loss_limit(self) -> None:
        state = _make_state(daily_pnl=-6_000.0, peak_equity=100_000.0)
        config = _make_config(max_daily_loss_pct=5.0)
        result = check_max_daily_loss(state, config)
        assert result.passed is False
        assert result.threshold_value == pytest.approx(-5_000.0)

    @pytest.mark.unit
    def test_operator_multiplier_tightens_limit(self) -> None:
        state = _make_state(daily_pnl=-3_000.0, peak_equity=100_000.0)
        config = _make_config(max_daily_loss_pct=5.0, global_risk_multiplier=0.5)
        result = check_max_daily_loss(state, config)
        assert result.passed is False
        assert result.threshold_value == pytest.approx(-2_500.0)

    @pytest.mark.unit
    def test_loss_without_known_equity_fails_closed(self) -> None:
        state = _make_state(daily_pnl=-1.0, peak_equity=0.0)
        config = _make_config(max_daily_loss_pct=5.0)
        result = check_max_daily_loss(state, config)
        assert result.passed is False
        assert result.threshold_value is None
        assert "equity" in (result.reason or "")

    @pytest.mark.unit
    def test_no_loss_passes_without_known_equity(self) -> None:
        state = _make_state(daily_pnl=0.0, peak_equity=0.0)
        config = _make_config(max_daily_loss_pct=5.0)
        result = check_max_daily_loss(state, config)
        assert result.passed is True
        assert result.threshold_value is None


class TestCheckMaxDrawdown:
    """Tests for check_max_drawdown."""

    @pytest.mark.unit
    def test_passes_when_no_drawdown(self) -> None:
        state = _make_state(current_drawdown_pct=0.0)
        config = _make_config(max_drawdown_pct=15.0)
        result = check_max_drawdown(state, config)
        assert result.passed is True

    @pytest.mark.unit
    def test_passes_within_limit(self) -> None:
        state = _make_state(current_drawdown_pct=10.0)
        config = _make_config(max_drawdown_pct=15.0)
        result = check_max_drawdown(state, config)
        assert result.passed is True

    @pytest.mark.unit
    def test_fails_beyond_limit(self) -> None:
        state = _make_state(current_drawdown_pct=20.0)
        config = _make_config(max_drawdown_pct=15.0)
        result = check_max_drawdown(state, config)
        assert result.passed is False

    @pytest.mark.unit
    def test_risk_multiplier_loosens_limit(self) -> None:
        state = _make_state(current_drawdown_pct=20.0)
        config = _make_config(max_drawdown_pct=15.0, global_risk_multiplier=2.0)
        result = check_max_drawdown(state, config)
        assert result.passed is True  # 20 < 15*2=30


class TestCheckMaxConcurrentPositions:
    """Tests for check_max_concurrent_positions."""

    @pytest.mark.unit
    def test_passes_below_max(self) -> None:
        state = _make_state(open_position_count=5)
        config = _make_config(max_concurrent_positions=20)
        result = check_max_concurrent_positions(state, config)
        assert result.passed is True

    @pytest.mark.unit
    def test_fails_at_max(self) -> None:
        state = _make_state(open_position_count=20)
        config = _make_config(max_concurrent_positions=20)
        result = check_max_concurrent_positions(state, config)
        assert result.passed is False

    @pytest.mark.unit
    def test_fails_above_max(self) -> None:
        state = _make_state(open_position_count=25)
        config = _make_config(max_concurrent_positions=20)
        result = check_max_concurrent_positions(state, config)
        assert result.passed is False


class TestCheckStaleData:
    """Tests for check_stale_data."""

    @pytest.mark.unit
    def test_passes_fresh_data(self) -> None:
        from datetime import datetime

        clock = SimulationClock(datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC))
        set_clock(clock)
        # trace_id with fresh epoch ms (same as clock)
        epoch_ms = int(clock.timestamp() * 1000)
        request = _make_request(trace_id=f"{epoch_ms}-abc-def")
        config = _make_config(stale_data_threshold_s=60)
        result = check_stale_data(request, config)
        assert result.passed is True

    @pytest.mark.unit
    def test_fails_stale_data(self) -> None:
        from datetime import datetime

        clock = SimulationClock(datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC))
        set_clock(clock)
        # trace_id 120 seconds ago
        epoch_ms = int((clock.timestamp() - 120) * 1000)
        request = _make_request(trace_id=f"{epoch_ms}-abc-def")
        config = _make_config(stale_data_threshold_s=60)
        result = check_stale_data(request, config)
        assert result.passed is False

    @pytest.mark.unit
    def test_passes_no_timestamp_in_trace_id(self) -> None:
        request = _make_request(trace_id="uuid-only-no-timestamp")
        config = _make_config(stale_data_threshold_s=60)
        result = check_stale_data(request, config)
        assert result.passed is True


class TestCheckExchangeHealth:
    """Tests for check_exchange_health."""

    @pytest.mark.unit
    def test_passes_healthy(self) -> None:
        result = check_exchange_health("healthy")
        assert result.passed is True

    @pytest.mark.unit
    def test_fails_degraded(self) -> None:
        result = check_exchange_health("degraded")
        assert result.passed is False

    @pytest.mark.unit
    def test_fails_down(self) -> None:
        result = check_exchange_health("down")
        assert result.passed is False
        assert result.current_value == 0.0

    @pytest.mark.unit
    def test_fails_unknown(self) -> None:
        result = check_exchange_health("unknown")
        assert result.passed is False

    @pytest.mark.unit
    def test_case_insensitive(self) -> None:
        result = check_exchange_health("HEALTHY")
        assert result.passed is True


# ===================================================================
# Tier 2 checks
# ===================================================================


class TestCheckGrossExposure:
    """Tests for check_gross_exposure."""

    @pytest.mark.unit
    def test_passes_below_limit(self) -> None:
        state = _make_state(gross_exposure=10_000)
        request = _make_request(notional_value="5000")
        config = _make_config(max_gross_exposure_pct=200.0, max_notional=50_000)
        result = check_gross_exposure(state, request, config)
        assert result.passed is True

    @pytest.mark.unit
    def test_fails_above_limit(self) -> None:
        # threshold = 200% of the 100k paper equity = 200_000
        state = _make_state(gross_exposure=190_000, peak_equity=100_000.0)
        request = _make_request(notional_value="20000")
        config = _make_config(max_gross_exposure_pct=200.0, max_notional=50_000)
        result = check_gross_exposure(state, request, config)
        assert result.passed is False
        assert result.threshold_value == pytest.approx(200_000.0)
        assert "200.0% of $100,000 equity" in (result.reason or "")

    @pytest.mark.unit
    def test_the_limit_is_a_share_of_equity_not_of_max_notional(self) -> None:
        # 110k gross was over 200% of the $50,000 max_notional; it is well under 200% of 100k.
        state = _make_state(gross_exposure=90_000, peak_equity=100_000.0)
        request = _make_request(notional_value="20000")
        config = _make_config(max_gross_exposure_pct=200.0, max_notional=50_000)
        assert check_gross_exposure(state, request, config).passed is True

    @pytest.mark.unit
    def test_fails_closed_while_equity_is_unknown(self) -> None:
        state = _make_state(gross_exposure=0, peak_equity=0.0)
        result = check_gross_exposure(state, _make_request(notional_value="100"), _make_config())
        assert result.passed is False
        assert "equity not yet known" in (result.reason or "")


class TestCheckNetExposure:
    """Tests for check_net_exposure."""

    @pytest.mark.unit
    def test_long_passes_below_limit(self) -> None:
        state = _make_state(net_exposure=10_000)
        request = _make_request(notional_value="5000", direction="long")
        config = _make_config(max_net_exposure_pct=100.0, max_notional=50_000)
        result = check_net_exposure(state, request, config)
        assert result.passed is True

    @pytest.mark.unit
    def test_short_reduces_net(self) -> None:
        state = _make_state(net_exposure=40_000)
        request = _make_request(notional_value="10000", direction="short")
        # projected_net = 40000 - 10000 = 30000, abs = 30000
        # threshold = 100% * 50000/100 = 50000
        config = _make_config(max_net_exposure_pct=100.0, max_notional=50_000)
        result = check_net_exposure(state, request, config)
        assert result.passed is True

    @pytest.mark.unit
    def test_fails_on_excessive_net(self) -> None:
        state = _make_state(net_exposure=95_000, peak_equity=100_000.0)
        request = _make_request(notional_value="10000", direction="long")
        # projected = 105000, threshold = 100% of the 100k paper equity
        config = _make_config(max_net_exposure_pct=100.0, max_notional=50_000)
        result = check_net_exposure(state, request, config)
        assert result.passed is False
        assert result.threshold_value == pytest.approx(100_000.0)
        assert "100.0% of $100,000 equity" in (result.reason or "")

    @pytest.mark.unit
    def test_the_limit_is_a_share_of_equity_not_of_max_notional(self) -> None:
        # 55k net was over 100% of the $50,000 max_notional; it is under 100% of 100k.
        state = _make_state(net_exposure=45_000, peak_equity=100_000.0)
        request = _make_request(notional_value="10000", direction="long")
        config = _make_config(max_net_exposure_pct=100.0, max_notional=50_000)
        assert check_net_exposure(state, request, config).passed is True

    @pytest.mark.unit
    def test_fails_closed_while_equity_is_unknown(self) -> None:
        state = _make_state(net_exposure=0, peak_equity=0.0)
        result = check_net_exposure(state, _make_request(notional_value="100"), _make_config())
        assert result.passed is False
        assert "equity not yet known" in (result.reason or "")

    @pytest.mark.unit
    def test_unknown_direction_fails(self) -> None:
        """Defense-in-depth: direction is now constrained at the contract
        layer (``Literal["long", "short", "close_long", "close_short"]``),
        so a malformed direction cannot arrive via HTTP. We still verify
        the check's fail-closed branch by constructing the model without
        validation — this guards against programmatic construction paths
        that skip Pydantic (e.g. ``model_construct``).
        """
        state = _make_state(net_exposure=0)
        request = RiskRequest.model_construct(
            symbol="BTCUSDT",
            direction="foobar",
            strategy_id="example-momentum-v1",
            strategy_version="1.0.0",
            quantity=Decimal("0.1"),
            notional_value=Decimal("5000"),
            environment="paper",
            trace_id="test-trace-001",
            trade_group_id=None,
            position_type="directional",
        )
        config = _make_config()
        result = check_net_exposure(state, request, config)
        assert result.passed is False
        assert "Unknown direction" in (result.reason or "")

    @pytest.mark.unit
    def test_close_long_subtracts(self) -> None:
        state = _make_state(net_exposure=30_000)
        request = _make_request(notional_value="10000", direction="close_long")
        config = _make_config(max_net_exposure_pct=100.0, max_notional=50_000)
        result = check_net_exposure(state, request, config)
        # projected = 30000 - 10000 = 20000
        assert result.passed is True

    @pytest.mark.unit
    def test_close_short_adds(self) -> None:
        state = _make_state(net_exposure=-20_000)
        request = _make_request(notional_value="5000", direction="close_short")
        config = _make_config(max_net_exposure_pct=100.0, max_notional=50_000)
        result = check_net_exposure(state, request, config)
        # projected = -20000 + 5000 = -15000, abs = 15000
        assert result.passed is True
