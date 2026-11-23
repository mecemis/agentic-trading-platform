"""Tests for risk engine contracts."""

from __future__ import annotations

from decimal import Decimal

import pytest

from platform_risk.contracts import RiskCheckResult, RiskRequest, RiskResponse


@pytest.mark.unit
class TestRiskContracts:
    """Risk request/response validation."""

    def test_risk_request_creation(self) -> None:
        req = RiskRequest(
            symbol="BTC-USDT",
            direction="long",
            strategy_id="momentum-v1",
            quantity=Decimal("0.1"),
            notional_value=Decimal("6500.00"),
            environment="paper",
            trace_id="trace-123",
        )
        assert req.position_type == "directional"
        assert req.trade_group_id is None

    def test_risk_response_approved(self) -> None:
        resp = RiskResponse(
            verdict="approved",
            checks_passed=[
                RiskCheckResult(check_name="max_position", passed=True),
            ],
        )
        assert resp.verdict == "approved"
        assert len(resp.checks_passed) == 1

    def test_risk_response_rejected(self) -> None:
        resp = RiskResponse(
            verdict="rejected",
            checks_failed=[
                RiskCheckResult(
                    check_name="max_daily_loss",
                    passed=False,
                    reason="Daily loss exceeds 5%",
                    current_value=5.2,
                    threshold_value=5.0,
                ),
            ],
        )
        assert resp.verdict == "rejected"
        assert not resp.checks_failed[0].passed
