"""Unit tests for the paper-drift guard in the watchdog scheduler.

Pins the contract: when ``paper_drift_count`` returns > 0, the
scheduler MUST drop paper positions from the tick before detection,
so paper-side close intents never fire on stale state. Live positions
must still flow through normally — the guard is paper-specific.

See docs/runbooks/2026-05-08-paper-portfolio-drift-and-fix.md for the
incident this guard prevents.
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
        symbol="ETH-USDT",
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
    paper_drift: int | None,
) -> WatchdogDeps:
    db_factory = MagicMock()
    db_factory.return_value.__aenter__ = AsyncMock()
    # ``AsyncMock()`` for ``__aexit__`` defaults to returning a truthy
    # object, which Python interprets as "exception handled" and silently
    # swallows any exception raised inside the ``async with`` block.
    # Force ``False`` so exceptions propagate as they would in production.
    db_factory.return_value.__aexit__ = AsyncMock(return_value=False)
    return WatchdogDeps(
        db_session_factory=db_factory,
        open_positions=AsyncMock(return_value=positions),
        degraded_strategies=AsyncMock(return_value={}),
        clock=lambda: _NOW,
        paper_drift_count=(AsyncMock(return_value=paper_drift) if paper_drift is not None else None),
    )


@pytest.mark.unit
async def test_drift_zero_keeps_paper_violations() -> None:
    """drift==0 → paper rows participate in detection as usual."""
    paper_position = _pos("paper")
    deps = _deps(positions=[paper_position], paper_drift=0)
    summary = await check_once(deps, settings=_settings())
    assert summary.positions_seen == 1
    assert summary.violations_found >= 1


@pytest.mark.unit
async def test_drift_positive_drops_paper_violations() -> None:
    """drift>0 → paper rows are filtered out before detection.

    The position would otherwise emit stale_position + drawdown_breach.
    With drift>0, neither fires because the position is dropped before
    the detector sees it.
    """
    paper_position = _pos("paper")
    deps = _deps(positions=[paper_position], paper_drift=3)
    summary = await check_once(deps, settings=_settings())
    assert summary.positions_seen == 0  # paper position dropped
    assert summary.violations_found == 0


@pytest.mark.unit
async def test_drift_positive_keeps_live_violations() -> None:
    """drift>0 only filters PAPER. Live positions still flow through."""
    paper_position = _pos("paper", sid="paper-s1")
    live_position = _pos("live", sid="live-s1")
    deps = _deps(positions=[paper_position, live_position], paper_drift=2)
    summary = await check_once(deps, settings=_settings())
    # Live survives; paper dropped.
    assert summary.positions_seen == 1
    assert summary.violations_found >= 1


@pytest.mark.unit
async def test_drift_count_none_disables_guard() -> None:
    """No paper_drift_count dep → behaves as before (back-compat)."""
    paper_position = _pos("paper")
    deps = _deps(positions=[paper_position], paper_drift=None)
    summary = await check_once(deps, settings=_settings())
    assert summary.positions_seen == 1
    assert summary.violations_found >= 1


@pytest.mark.unit
async def test_drift_check_failure_does_not_kill_tick() -> None:
    """If the paper_drift_count reader raises, the tick fails cleanly
    rather than acting on potentially stale data — fail-closed."""
    paper_position = _pos("paper")
    deps = _deps(positions=[paper_position], paper_drift=0)
    deps.paper_drift_count.side_effect = RuntimeError("DB unavailable")
    summary = await check_once(deps, settings=_settings())
    assert summary.status == "failed"
    # Importantly: no close intents got published. The tick aborts before detection.
    assert summary.close_attempted == 0
