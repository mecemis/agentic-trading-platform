"""Tests for the RiskEngine orchestrator.

Verifies:
- Tier 1 → Tier 2 sequencing
- Fail-closed on exception
- Metric recording
- Verdict correctness
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from risk_engine_svc.config import RiskEngineSettings
from risk_engine_svc.engine import RiskEngine

from platform_risk.contracts import RiskRequest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_state(**overrides) -> MagicMock:
    defaults = {
        "kill_switch_active": False,
        "kill_switch_reason": None,
        "maintenance_mode": False,
        "disabled_symbols": [],
        "daily_pnl": 0.0,
        "current_drawdown_pct": 0.0,
        "open_position_count": 5,
        "gross_exposure": 10_000.0,
        "net_exposure": 5_000.0,
        # The aggregate-leverage check reads peak_equity; a bare MagicMock
        # attribute coerces to 1.0 and makes every intent look 10,000x levered.
        "peak_equity": 100_000.0,
    }
    defaults.update(overrides)
    state = MagicMock()
    for k, v in defaults.items():
        setattr(state, k, v)
    return state


def _make_request(**overrides) -> RiskRequest:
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
# Tests
# ===================================================================


class TestRiskEngineEvaluate:
    """Tests for RiskEngine.evaluate()."""

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_approves_valid_intent(self) -> None:
        engine = RiskEngine(_make_config())
        state = _make_state()
        request = _make_request(notional_value="1000")
        response = await engine.evaluate(request, state)
        assert response.verdict == "approved"
        assert len(response.checks_passed) > 0
        assert len(response.checks_failed) == 0

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_rejects_when_kill_switch_active(self) -> None:
        engine = RiskEngine(_make_config())
        state = _make_state(kill_switch_active=True, kill_switch_reason="Emergency")
        request = _make_request()
        response = await engine.evaluate(request, state)
        assert response.verdict == "rejected"
        failed_names = [c.check_name for c in response.checks_failed]
        assert "kill_switch" in failed_names

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_tier2_skipped_when_tier1_fails(self) -> None:
        """If any Tier 1 check fails, Tier 2 should not run."""
        engine = RiskEngine(_make_config())
        state = _make_state(kill_switch_active=True)
        request = _make_request()
        response = await engine.evaluate(request, state)
        assert response.verdict == "rejected"
        all_check_names = {c.check_name for c in response.checks_passed} | {
            c.check_name for c in response.checks_failed
        }
        # Tier 2 checks should not appear
        assert "gross_exposure" not in all_check_names
        assert "net_exposure" not in all_check_names

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_tier2_runs_when_tier1_passes(self) -> None:
        engine = RiskEngine(_make_config())
        state = _make_state()
        request = _make_request(notional_value="1000")
        response = await engine.evaluate(request, state)
        all_check_names = {c.check_name for c in response.checks_passed} | {
            c.check_name for c in response.checks_failed
        }
        assert "gross_exposure" in all_check_names
        assert "net_exposure" in all_check_names

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_fail_closed_on_exception(self) -> None:
        """If an internal error occurs, verdict must be REJECT."""
        engine = RiskEngine(_make_config())
        # Pass a state that will cause an error (e.g. missing attribute)
        broken_state = MagicMock()
        broken_state.kill_switch_active = MagicMock(side_effect=RuntimeError("boom"))
        request = _make_request()
        response = await engine.evaluate(request, broken_state)
        assert response.verdict == "rejected"
        failed_names = [c.check_name for c in response.checks_failed]
        assert "internal_error" in failed_names

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_rejects_oversized_notional(self) -> None:
        engine = RiskEngine(_make_config(max_notional=5_000))
        state = _make_state()
        request = _make_request(notional_value="10000")
        response = await engine.evaluate(request, state)
        assert response.verdict == "rejected"
        failed_names = [c.check_name for c in response.checks_failed]
        assert "max_notional" in failed_names

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_utilization_in_response(self) -> None:
        engine = RiskEngine(_make_config())
        state = _make_state(open_position_count=3, daily_pnl=-100.0)
        request = _make_request(notional_value="1000")
        response = await engine.evaluate(request, state)
        assert "open_positions" in response.utilization
        assert response.utilization["open_positions"] == 3
        assert response.utilization["daily_pnl"] == -100.0

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_exchange_health_degraded_rejects(self) -> None:
        engine = RiskEngine(_make_config())
        state = _make_state()
        request = _make_request(notional_value="1000")
        response = await engine.evaluate(request, state, exchange_health="degraded")
        assert response.verdict == "rejected"
        failed_names = [c.check_name for c in response.checks_failed]
        assert "exchange_health" in failed_names

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_multiple_failures_all_reported(self) -> None:
        """When multiple Tier 1 checks fail, all should appear in checks_failed."""
        engine = RiskEngine(_make_config(max_notional=100))
        state = _make_state(
            kill_switch_active=True,
            maintenance_mode=True,
        )
        request = _make_request(notional_value="200")
        response = await engine.evaluate(request, state)
        assert response.verdict == "rejected"
        failed_names = {c.check_name for c in response.checks_failed}
        assert "kill_switch" in failed_names
        assert "maintenance_mode" in failed_names
        assert "max_notional" in failed_names
