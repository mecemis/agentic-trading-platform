"""End-to-end watchdog auto-close: real DB seed → mock risk → captured NATS.

Seeds a stale position into ``portfolio.positions``, runs ``check_once``
with auto-close enabled, mocks risk-engine to approve, captures NATS
publishes via a callable. Asserts the publish landed on the right
subject with a payload that the existing execution-svc subscriptions
can consume.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from portfolio_state_svc.config import PortfolioStateSettings
from portfolio_state_svc.watchdog.scheduler import WatchdogDeps, check_once
from portfolio_state_svc.watchdog.wiring import build_default_watchdog_deps
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    async_sessionmaker,
    create_async_engine,
)

from platform_events.envelope import EventEnvelope
from platform_risk.contracts import RiskCheckResult, RiskResponse

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def _db_url() -> str:
    raw = os.environ.get("DATABASE_URL") or os.environ.get(
        "PLATFORM_DATABASE_URL",
        "postgresql+asyncpg://platform:platform@localhost:5432/platform",
    )
    if raw.startswith("postgresql://"):
        return raw.replace("postgresql://", "postgresql+asyncpg://", 1)
    return raw


@pytest.fixture()
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(_db_url())
    sm = async_sessionmaker(engine, expire_on_commit=False)
    async with sm() as session:
        yield session
    await engine.dispose()


@pytest.fixture()
async def cleanup(db: AsyncSession) -> AsyncIterator[str]:
    sid = f"e2e-watchdog-close-{uuid4().hex[:8]}"
    await db.execute(
        text("DELETE FROM portfolio.positions WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.commit()
    yield sid
    await db.execute(
        text("DELETE FROM portfolio.positions WHERE strategy_id = :sid"),
        {"sid": sid},
    )
    await db.commit()


@pytest.mark.integration
async def test_check_once_auto_close_publishes_intent_approved(
    db: AsyncSession,
    cleanup: str,
) -> None:
    """Seed a stale position, mock risk-engine approving, capture NATS publish."""
    sid = cleanup
    now = datetime.now(UTC)  # clock-ban-allow: integration test, real clock

    await db.execute(
        text("""
            INSERT INTO portfolio.positions
              (environment, symbol, strategy_id, side, quantity, avg_entry_price,
               current_price, unrealized_pnl, opened_at, updated_at)
            VALUES
              ('paper', 'BTC-USDT', :sid, 'long', 1.5, 50000.0, 51000.0, 1500.0,
               :opened, :now)
        """),
        {"sid": sid, "opened": now - timedelta(hours=200), "now": now},
    )
    await db.commit()

    captured_publishes: list[tuple[str, EventEnvelope]] = []

    async def fake_publish(subject: str, envelope: EventEnvelope) -> None:
        captured_publishes.append((subject, envelope))

    risk_client = AsyncMock()
    risk_client.evaluate.return_value = RiskResponse(
        verdict="approved",
        checks_passed=[
            RiskCheckResult(check_name="net_exposure", passed=True),
            RiskCheckResult(check_name="max_concurrent_positions", passed=True),
        ],
        checks_failed=[],
    )

    settings = PortfolioStateSettings(
        watchdog_enabled=True,
        watchdog_auto_close_enabled=True,
    )
    deps_default, engine = build_default_watchdog_deps(
        settings,
        clock=lambda: now,
        nats_bus=None,
    )

    deps = WatchdogDeps(
        db_session_factory=deps_default.db_session_factory,
        open_positions=deps_default.open_positions,
        degraded_strategies=deps_default.degraded_strategies,
        clock=deps_default.clock,
        risk_client=risk_client,
        nats_publish=fake_publish,
    )

    try:
        summary = await check_once(deps, settings=settings)

        assert summary.status == "completed"
        assert summary.positions_seen >= 1
        assert summary.violations_found >= 1
        assert summary.close_attempted >= 1
        assert summary.close_approved_published >= 1

        # Risk-engine was called with a close intent for our seeded sid.
        # (Other positions may exist in the dev DB; we only assert OURS fired.)
        our_calls = [call for call in risk_client.evaluate.await_args_list if call.args[0].strategy_id == sid]
        assert len(our_calls) == 1, f"expected exactly one close request for {sid}, got {len(our_calls)}"
        req = our_calls[0].args[0]
        assert req.symbol == "BTC-USDT"
        assert req.direction == "close_long"
        assert req.environment == "paper"

        # NATS landed on the right subject with the right payload for our sid.
        our_publishes = [(subject, env) for subject, env in captured_publishes if env.payload.get("strategy_id") == sid]
        assert len(our_publishes) == 1, f"expected exactly one publish for {sid}, got {len(our_publishes)}"
        subject, envelope = our_publishes[0]
        assert subject == "signals.paper.intent.approved.BTC-USDT"
        assert envelope.event_type == "signal.intent.approved"
        assert envelope.environment == "paper"
        assert envelope.payload["symbol"] == "BTC-USDT"
        assert envelope.payload["direction"] == "close_long"
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_check_once_auto_close_disabled_does_not_publish(
    db: AsyncSession,
    cleanup: str,
) -> None:
    """Same seeded violation, auto-close OFF → log-only, no risk/NATS calls."""
    sid = cleanup
    now = datetime.now(UTC)  # clock-ban-allow: integration test, real clock

    await db.execute(
        text("""
            INSERT INTO portfolio.positions
              (environment, symbol, strategy_id, side, quantity, avg_entry_price,
               current_price, unrealized_pnl, opened_at, updated_at)
            VALUES
              ('paper', 'BTC-USDT', :sid, 'long', 1.5, 50000.0, 51000.0, 1500.0,
               :opened, :now)
        """),
        {"sid": sid, "opened": now - timedelta(hours=200), "now": now},
    )
    await db.commit()

    risk_client = AsyncMock()
    nats_publish = AsyncMock()

    settings = PortfolioStateSettings(
        watchdog_enabled=True,
        watchdog_auto_close_enabled=False,
    )
    deps_default, engine = build_default_watchdog_deps(
        settings,
        clock=lambda: now,
        nats_bus=None,
    )

    deps = WatchdogDeps(
        db_session_factory=deps_default.db_session_factory,
        open_positions=deps_default.open_positions,
        degraded_strategies=deps_default.degraded_strategies,
        clock=deps_default.clock,
        risk_client=risk_client,
        nats_publish=nats_publish,
    )

    try:
        summary = await check_once(deps, settings=settings)

        # Our seeded position is at least one of the violations; auto-close
        # OFF means zero close attempts regardless of how many violations
        # the dev DB contains.
        assert summary.violations_found >= 1
        assert summary.close_attempted == 0
        risk_client.evaluate.assert_not_called()
        nats_publish.assert_not_called()
    finally:
        await engine.dispose()
