"""Unit tests for watchdog scheduler — check_once with mocked deps."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from portfolio_state_svc.config import PortfolioStateSettings
from portfolio_state_svc.watchdog.models import OpenPositionView
from portfolio_state_svc.watchdog.scheduler import (
    WatchdogDeps,
    check_once,
    run_forever,
)

_NOW = datetime(2026, 4, 29, 12, 0, 0, tzinfo=UTC)


def _settings() -> PortfolioStateSettings:
    return PortfolioStateSettings(watchdog_enabled=True)


def _pos() -> OpenPositionView:
    return OpenPositionView(
        environment="paper",
        venue="binance-global-perp",
        symbol="BTC-USDT",
        strategy_id="s1",
        side="long",
        quantity=1.0,
        avg_entry_price=100.0,
        current_price=80.0,
        unrealized_pnl=-20.0,
        opened_at=_NOW - timedelta(hours=200),
        updated_at=_NOW,
    )


def _make_deps(
    *,
    positions: list[OpenPositionView],
    degraded: dict[str, tuple[datetime, str | None]] | None = None,
) -> WatchdogDeps:
    db_factory = MagicMock()
    db_factory.return_value.__aenter__ = AsyncMock()
    db_factory.return_value.__aexit__ = AsyncMock()
    return WatchdogDeps(
        db_session_factory=db_factory,
        open_positions=AsyncMock(return_value=positions),
        degraded_strategies=AsyncMock(return_value=degraded or {}),
        clock=lambda: _NOW,
    )


@pytest.mark.unit
async def test_check_once_no_positions_no_violations() -> None:
    deps = _make_deps(positions=[])
    summary = await check_once(deps, settings=_settings())
    assert summary.positions_seen == 0
    assert summary.violations_found == 0
    assert summary.status == "completed"


@pytest.mark.unit
async def test_check_once_stale_position_emits_violation() -> None:
    deps = _make_deps(positions=[_pos()])
    summary = await check_once(deps, settings=_settings())
    assert summary.positions_seen == 1
    assert summary.violations_found >= 1  # stale + drawdown both fire
    # _pos() is opened_hours_ago=200 (past 168h threshold) AND -20 unrealized
    # PnL on $100 notional (20% drawdown vs 15% threshold) — both rules fire.
    assert "stale_position" in summary.by_kind
    assert "drawdown_breach" in summary.by_kind


@pytest.mark.unit
async def test_check_once_failed_status_on_reader_exception() -> None:
    deps = _make_deps(positions=[])
    deps.open_positions.side_effect = RuntimeError("DB unavailable")
    summary = await check_once(deps, settings=_settings())
    assert summary.status == "failed"


@pytest.mark.unit
async def test_run_forever_re_raises_cancellation() -> None:
    deps = _make_deps(positions=[])
    settings = _settings()
    settings = settings.model_copy(update={"watchdog_interval_seconds": 1})

    task = asyncio.create_task(run_forever(deps, settings=settings))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
