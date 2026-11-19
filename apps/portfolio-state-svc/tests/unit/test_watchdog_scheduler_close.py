"""Auto-close branch tests — auto-close path with mocked deps."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from portfolio_state_svc.config import PortfolioStateSettings
from portfolio_state_svc.watchdog.models import OpenPositionView
from portfolio_state_svc.watchdog.scheduler import WatchdogDeps, check_once

from platform_risk.contracts import RiskCheckResult, RiskResponse

_NOW = datetime(2026, 4, 29, 12, 0, 0, tzinfo=UTC)


def _violating_position() -> OpenPositionView:
    """Position that triggers stale_position rule (>168h old)."""
    return OpenPositionView(
        environment="paper",
        venue="binance-global-perp",
        symbol="BTC-USDT",
        strategy_id="s1",
        side="long",
        quantity=1.0,
        avg_entry_price=100.0,
        current_price=110.0,
        unrealized_pnl=0.0,
        opened_at=_NOW - timedelta(hours=200),
        updated_at=_NOW,
    )


def _settings_auto_close(*, enabled: bool) -> PortfolioStateSettings:
    return PortfolioStateSettings(
        watchdog_enabled=True,
        watchdog_auto_close_enabled=enabled,
    )


def _make_deps(
    *,
    positions: list[OpenPositionView],
    degraded: dict[str, tuple[datetime, str | None]] | None = None,
    risk_verdict: str = "approved",
    risk_raises: Exception | None = None,
    nats_raises: Exception | None = None,
) -> WatchdogDeps:
    db_factory = MagicMock()
    db_factory.return_value.__aenter__ = AsyncMock()
    db_factory.return_value.__aexit__ = AsyncMock()

    risk_client = AsyncMock()
    if risk_raises is not None:
        risk_client.evaluate.side_effect = risk_raises
    else:
        if risk_verdict == "approved":
            risk_client.evaluate.return_value = RiskResponse(
                verdict=risk_verdict,
                checks_passed=[RiskCheckResult(check_name="ok", passed=True)],
                checks_failed=[],
            )
        else:
            risk_client.evaluate.return_value = RiskResponse(
                verdict=risk_verdict,
                checks_passed=[],
                checks_failed=[
                    RiskCheckResult(
                        check_name="kill_switch",
                        passed=False,
                        reason="active",
                    ),
                ],
            )

    nats_publish = AsyncMock()
    if nats_raises is not None:
        nats_publish.side_effect = nats_raises

    return WatchdogDeps(
        db_session_factory=db_factory,
        open_positions=AsyncMock(return_value=positions),
        degraded_strategies=AsyncMock(return_value=degraded or {}),
        clock=lambda: _NOW,
        risk_client=risk_client,
        nats_publish=nats_publish,
    )


@pytest.mark.unit
async def test_auto_close_disabled_does_not_call_risk_engine() -> None:
    deps = _make_deps(positions=[_violating_position()])
    summary = await check_once(deps, settings=_settings_auto_close(enabled=False))
    deps.risk_client.evaluate.assert_not_called()
    deps.nats_publish.assert_not_called()
    assert summary.close_attempted == 0
    assert summary.close_approved_published == 0


@pytest.mark.unit
async def test_auto_close_approved_publishes_to_nats() -> None:
    deps = _make_deps(
        positions=[_violating_position()],
        risk_verdict="approved",
    )
    summary = await check_once(deps, settings=_settings_auto_close(enabled=True))
    assert summary.close_attempted == 1
    assert summary.close_approved_published == 1
    deps.risk_client.evaluate.assert_awaited_once()
    deps.nats_publish.assert_awaited_once()
    args, _ = deps.nats_publish.call_args
    subject = args[0]
    assert subject == "signals.paper.intent.approved.BTC-USDT"


@pytest.mark.unit
async def test_auto_close_risk_rejected_no_publish() -> None:
    deps = _make_deps(
        positions=[_violating_position()],
        risk_verdict="rejected",
    )
    summary = await check_once(deps, settings=_settings_auto_close(enabled=True))
    assert summary.close_attempted == 1
    assert summary.close_risk_rejected == 1
    assert summary.close_approved_published == 0
    deps.nats_publish.assert_not_called()


@pytest.mark.unit
async def test_auto_close_http_error_counted() -> None:
    deps = _make_deps(
        positions=[_violating_position()],
        risk_raises=httpx.TimeoutException("boom"),
    )
    summary = await check_once(deps, settings=_settings_auto_close(enabled=True))
    assert summary.close_attempted == 1
    assert summary.close_http_errors == 1
    deps.nats_publish.assert_not_called()


@pytest.mark.unit
async def test_auto_close_nats_error_counted_after_risk_approval() -> None:
    deps = _make_deps(
        positions=[_violating_position()],
        risk_verdict="approved",
        nats_raises=RuntimeError("NATS down"),
    )
    summary = await check_once(deps, settings=_settings_auto_close(enabled=True))
    assert summary.close_attempted == 1
    assert summary.close_nats_errors == 1
    assert summary.close_approved_published == 0


@pytest.mark.unit
async def test_auto_close_dedups_multiple_violations_per_position() -> None:
    """Position with both stale + degraded fires once for close, not twice."""
    deps = _make_deps(
        positions=[_violating_position()],
        degraded={"s1": (_NOW, "low_sharpe")},
    )
    summary = await check_once(deps, settings=_settings_auto_close(enabled=True))
    assert summary.violations_found >= 2
    assert "stale_position" in summary.by_kind
    assert "degraded_strategy" in summary.by_kind
    assert summary.close_attempted == 1
    deps.risk_client.evaluate.assert_awaited_once()
