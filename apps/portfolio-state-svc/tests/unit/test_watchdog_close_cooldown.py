"""A watchdog close is published once per cooldown, and only where it can execute.

2026-11-23: with live-execution stopped (flow-trader exclusive mode) the
watchdog re-published the same four protective closes every 60s tick for
weeks. Nothing consumed them, so ~105k approved intents piled up on the
live-execution durable consumer. Two guards close that hole:

* a per-position cooldown — a close already in flight is not re-sent every tick;
* ``watchdog_close_environments`` — violations in an environment whose
  execution service is not running are still detected and alerted, never
  published.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from portfolio_state_svc.config import PortfolioStateSettings
from portfolio_state_svc.watchdog.cooldown import CloseCooldown
from portfolio_state_svc.watchdog.models import OpenPositionView
from portfolio_state_svc.watchdog.scheduler import WatchdogDeps, check_once

from platform_risk.contracts import RiskResponse

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 11, 23, 17, 0, 0, tzinfo=UTC)


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _settings(**overrides: Any) -> PortfolioStateSettings:
    base: dict[str, Any] = {
        "watchdog_enabled": True,
        "watchdog_auto_close_enabled": False,
        "watchdog_protective_close_enabled": True,
        "watchdog_close_cooldown_seconds": 300,
    }
    base.update(overrides)
    return PortfolioStateSettings(**base)


def _breached(*, environment: str = "live", symbol: str = "SOL-USDT") -> OpenPositionView:
    """A long whose stop-loss (95) is below the current price (90): barrier_breach."""
    return OpenPositionView(
        environment=environment,
        venue="binance-global-perp",
        symbol=symbol,
        strategy_id="example-trend-v1",
        side="long",
        quantity=1.0,
        avg_entry_price=100.0,
        current_price=90.0,
        unrealized_pnl=-10.0,
        opened_at=_NOW - timedelta(hours=1),
        updated_at=_NOW,
        barrier_state={"stop_loss": "95", "take_profit": None},
    )


def _deps(
    positions: list[OpenPositionView],
    published: list[str],
    clock: _Clock,
    *,
    verdict: str = "approved",
    cooldown: CloseCooldown | None = None,
) -> WatchdogDeps:
    db_factory = MagicMock()
    db_factory.return_value.__aenter__ = AsyncMock()
    db_factory.return_value.__aexit__ = AsyncMock()
    risk_client = AsyncMock()
    risk_client.evaluate = AsyncMock(return_value=RiskResponse(verdict=verdict))

    async def _publish(subject: str, _envelope: Any) -> None:
        published.append(subject)

    return WatchdogDeps(
        db_session_factory=db_factory,
        open_positions=AsyncMock(return_value=positions),
        degraded_strategies=AsyncMock(return_value={}),
        clock=clock,
        risk_client=risk_client,
        nats_publish=_publish,
        close_cooldown=cooldown if cooldown is not None else CloseCooldown(),
    )


async def test_a_close_is_not_republished_on_the_next_tick() -> None:
    published: list[str] = []
    clock = _Clock(_NOW)
    deps = _deps([_breached()], published, clock)

    first = await check_once(deps, settings=_settings())
    clock.now = _NOW + timedelta(seconds=60)
    second = await check_once(deps, settings=_settings())

    assert published == ["signals.live.intent.approved.SOL-USDT"]
    assert first.close_approved_published == 1
    assert second.close_attempted == 0
    assert second.violations_found == first.violations_found  # still detected and alerted


async def test_the_close_is_retried_once_the_cooldown_has_passed() -> None:
    published: list[str] = []
    clock = _Clock(_NOW)
    deps = _deps([_breached()], published, clock)

    await check_once(deps, settings=_settings())
    clock.now = _NOW + timedelta(seconds=301)
    await check_once(deps, settings=_settings())

    assert len(published) == 2


async def test_the_cooldown_is_per_position() -> None:
    published: list[str] = []
    deps = _deps([_breached(symbol="SOL-USDT"), _breached(symbol="ETH-USDT")], published, _Clock(_NOW))

    await check_once(deps, settings=_settings())

    assert sorted(published) == ["signals.live.intent.approved.ETH-USDT", "signals.live.intent.approved.SOL-USDT"]


async def test_a_risk_rejection_does_not_start_the_cooldown() -> None:
    published: list[str] = []
    clock = _Clock(_NOW)
    cooldown = CloseCooldown()
    rejected = _deps([_breached()], published, clock, verdict="rejected", cooldown=cooldown)

    await check_once(rejected, settings=_settings())
    clock.now = _NOW + timedelta(seconds=60)
    approved = _deps([_breached()], published, clock, cooldown=cooldown)
    await check_once(approved, settings=_settings())

    assert published == ["signals.live.intent.approved.SOL-USDT"]


async def test_zero_cooldown_keeps_the_old_every_tick_behaviour() -> None:
    published: list[str] = []
    clock = _Clock(_NOW)
    deps = _deps([_breached()], published, clock)

    await check_once(deps, settings=_settings(watchdog_close_cooldown_seconds=0))
    clock.now = _NOW + timedelta(seconds=60)
    await check_once(deps, settings=_settings(watchdog_close_cooldown_seconds=0))

    assert len(published) == 2


async def test_an_environment_outside_the_close_list_is_alerted_but_never_published() -> None:
    published: list[str] = []
    deps = _deps([_breached(environment="live")], published, _Clock(_NOW))

    summary = await check_once(deps, settings=_settings(watchdog_close_environments=["paper"]))

    assert published == []
    assert summary.close_attempted == 0
    assert summary.violations_found >= 1


async def test_an_environment_in_the_close_list_is_still_closed() -> None:
    published: list[str] = []
    deps = _deps([_breached(environment="paper")], published, _Clock(_NOW))

    await check_once(deps, settings=_settings(watchdog_close_environments=["paper"]))

    assert published == ["signals.paper.intent.approved.SOL-USDT"]


def test_both_environments_are_closable_by_default() -> None:
    assert sorted(PortfolioStateSettings().watchdog_close_environments) == ["live", "paper"]


def test_settings_read_the_new_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PORTFOLIO_WATCHDOG_CLOSE_ENVIRONMENTS", '["paper"]')
    monkeypatch.setenv("PORTFOLIO_WATCHDOG_CLOSE_COOLDOWN_SECONDS", "900")

    settings = PortfolioStateSettings()

    assert settings.watchdog_close_environments == ["paper"]
    assert settings.watchdog_close_cooldown_seconds == 900


def test_cooldown_forgets_entries_once_they_expire() -> None:
    cooldown = CloseCooldown()
    key = ("live", "binance-global-perp", "SOL-USDT", "example-trend-v1")
    cooldown.record(key, at=_NOW)

    assert cooldown.is_cooling(key, now=_NOW + timedelta(seconds=10), cooldown_seconds=300)
    assert not cooldown.is_cooling(key, now=_NOW + timedelta(seconds=301), cooldown_seconds=300)
    assert len(cooldown) == 0
