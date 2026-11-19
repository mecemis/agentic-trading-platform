"""Unit tests for the live-drift guard in the watchdog scheduler.

Symmetric to the paper-drift guard. Pins the contract: when
``live_drift_count`` returns > 0, the scheduler MUST drop live
positions from the tick before detection, so live-side close intents
never fire on stale state. Paper positions are unaffected — each guard
is per-env.

The live drift case is materially worse than paper because real money
is on the exchange. Without this guard, the same incident class as
2026-05-08 (paper subscription gap → watchdog acted on stale data →
doubled positions) could happen on live and cause real losses.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from portfolio_state_svc.config import PortfolioStateSettings
from portfolio_state_svc.watchdog.models import OpenPositionView
from portfolio_state_svc.watchdog.scheduler import (
    WatchdogDeps,
    check_once,
)

_NOW = datetime(2026, 5, 9, 0, 0, 0, tzinfo=UTC)


def _settings() -> PortfolioStateSettings:
    return PortfolioStateSettings(watchdog_enabled=True)


def _pos(env: str, sid: str = "s1") -> OpenPositionView:
    return OpenPositionView(
        environment=env,
        venue="binance-global-perp",
        symbol="BTC-USDT",
        strategy_id=sid,
        side="long",
        quantity=1.0,
        avg_entry_price=100.0,
        current_price=80.0,
        unrealized_pnl=-20.0,  # 20% drawdown — fires drawdown_breach
        opened_at=_NOW - timedelta(hours=200),  # > 168h — fires stale_position
        updated_at=_NOW,
    )


def _deps(
    *,
    positions: list[OpenPositionView],
    paper_drift: int | None = 0,
    live_drift: int | None = 0,
) -> WatchdogDeps:
    db_factory = MagicMock()
    db_factory.return_value.__aenter__ = AsyncMock()
    db_factory.return_value.__aexit__ = AsyncMock(return_value=False)
    return WatchdogDeps(
        db_session_factory=db_factory,
        open_positions=AsyncMock(return_value=positions),
        degraded_strategies=AsyncMock(return_value={}),
        clock=lambda: _NOW,
        paper_drift_count=(AsyncMock(return_value=paper_drift) if paper_drift is not None else None),
        live_drift_count=(AsyncMock(return_value=live_drift) if live_drift is not None else None),
    )


@pytest.mark.unit
async def test_live_drift_zero_keeps_live_violations() -> None:
    """drift==0 → live rows participate in detection as usual."""
    live_position = _pos("live")
    deps = _deps(positions=[live_position], live_drift=0)
    summary = await check_once(deps, settings=_settings())
    assert summary.positions_seen == 1
    assert summary.violations_found >= 1


@pytest.mark.unit
async def test_live_drift_positive_drops_live_violations() -> None:
    """drift>0 → live rows are filtered out before detection.

    The position would otherwise emit stale_position + drawdown_breach.
    With drift>0, neither fires because the position is dropped before
    the detector sees it.
    """
    live_position = _pos("live")
    deps = _deps(positions=[live_position], live_drift=3)
    summary = await check_once(deps, settings=_settings())
    assert summary.positions_seen == 0  # live position dropped
    assert summary.violations_found == 0


@pytest.mark.unit
async def test_live_drift_positive_keeps_paper_violations() -> None:
    """drift>0 only filters LIVE. Paper positions still flow through
    (assuming paper_drift==0)."""
    live_position = _pos("live", sid="live-s1")
    paper_position = _pos("paper", sid="paper-s1")
    deps = _deps(
        positions=[live_position, paper_position],
        paper_drift=0,
        live_drift=2,
    )
    summary = await check_once(deps, settings=_settings())
    # Paper survives; live dropped.
    assert summary.positions_seen == 1
    assert summary.violations_found >= 1


@pytest.mark.unit
async def test_both_drifts_drop_both_envs() -> None:
    """If both paper and live drift, both env's positions get dropped."""
    live_position = _pos("live", sid="live-s1")
    paper_position = _pos("paper", sid="paper-s1")
    deps = _deps(
        positions=[live_position, paper_position],
        paper_drift=1,
        live_drift=1,
    )
    summary = await check_once(deps, settings=_settings())
    assert summary.positions_seen == 0
    assert summary.violations_found == 0


@pytest.mark.unit
async def test_live_drift_count_none_disables_guard() -> None:
    """No live_drift_count dep → behaves as before (back-compat)."""
    live_position = _pos("live")
    deps = _deps(positions=[live_position], live_drift=None)
    summary = await check_once(deps, settings=_settings())
    assert summary.positions_seen == 1
    assert summary.violations_found >= 1


@pytest.mark.unit
async def test_live_drift_check_failure_does_not_kill_tick() -> None:
    """If the live_drift_count reader raises, the tick fails closed —
    no live close intents fire on potentially stale data."""
    live_position = _pos("live")
    deps = _deps(positions=[live_position], live_drift=0)
    deps.live_drift_count = AsyncMock(side_effect=RuntimeError("DB unavailable"))
    summary = await check_once(deps, settings=_settings())
    assert summary.status == "failed"
    assert summary.close_attempted == 0
