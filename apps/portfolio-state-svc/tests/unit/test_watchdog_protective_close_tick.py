"""What a tick actually closes once the protective gate is on.

Complements the pure `_is_closable` tests: these drive `check_once` with mocked
deps so the wiring between detection, the gate, and the close path is exercised
end to end.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from portfolio_state_svc.config import PortfolioStateSettings
from portfolio_state_svc.watchdog.models import OpenPositionView
from portfolio_state_svc.watchdog.scheduler import WatchdogDeps, check_once

from platform_risk.contracts import RiskResponse

_NOW = datetime(2026, 8, 22, 12, 0, 0, tzinfo=UTC)


def _protective_only() -> PortfolioStateSettings:
    return PortfolioStateSettings(
        watchdog_enabled=True,
        watchdog_auto_close_enabled=False,
        watchdog_protective_close_enabled=True,
    )


def _manual_position(
    *,
    venue: str = "binance-global-perp",
    symbol: str = "BTC-USDT",
    current_price: float = 90.0,
    stop_loss: str | None = "95",
    opened_hours_ago: int = 1,
) -> OpenPositionView:
    return OpenPositionView(
        environment="paper",
        venue=venue,
        symbol=symbol,
        strategy_id="manual",
        side="long",
        quantity=1.0,
        avg_entry_price=100.0,
        current_price=current_price,
        unrealized_pnl=(current_price - 100.0),
        opened_at=_NOW - timedelta(hours=opened_hours_ago),
        updated_at=_NOW,
        barrier_state=None if stop_loss is None else {"stop_loss": stop_loss, "take_profit": None},
    )


def _make_deps(positions: list[OpenPositionView], published: list[Any]) -> WatchdogDeps:
    db_factory = MagicMock()
    db_factory.return_value.__aenter__ = AsyncMock()
    db_factory.return_value.__aexit__ = AsyncMock()

    risk_client = AsyncMock()
    risk_client.evaluate = AsyncMock(return_value=RiskResponse(verdict="approved"))

    async def _publish(subject: str, envelope: Any) -> None:
        published.append(subject)

    return WatchdogDeps(
        db_session_factory=db_factory,
        open_positions=AsyncMock(return_value=positions),
        degraded_strategies=AsyncMock(return_value={}),
        clock=lambda: _NOW,
        risk_client=risk_client,
        nats_publish=_publish,
    )


@pytest.mark.unit
async def test_a_breached_stop_is_closed() -> None:
    published: list[Any] = []
    summary = await check_once(_make_deps([_manual_position()], published), settings=_protective_only())

    assert summary.by_kind.get("barrier_breach") == 1
    assert summary.close_approved_published == 1
    assert published == ["signals.paper.intent.approved.BTC-USDT"]


@pytest.mark.unit
async def test_an_old_but_unbreached_position_is_left_alone() -> None:
    """The reason the narrow gate exists: age is not a stop."""
    published: list[Any] = []
    old_and_winning = _manual_position(current_price=140.0, opened_hours_ago=24 * 30)
    summary = await check_once(_make_deps([old_and_winning], published), settings=_protective_only())

    assert summary.by_kind.get("stale_position") == 1
    assert summary.close_attempted == 0
    assert published == []


@pytest.mark.unit
async def test_same_symbol_on_two_venues_both_close() -> None:
    """Regression: a venue-less dedupe key closed one and dropped the other."""
    published: list[Any] = []
    positions = [
        _manual_position(venue="binance-global-perp"),
        _manual_position(venue="okx-spot"),
    ]
    summary = await check_once(_make_deps(positions, published), settings=_protective_only())

    assert summary.by_kind.get("barrier_breach") == 2
    assert summary.close_approved_published == 2
