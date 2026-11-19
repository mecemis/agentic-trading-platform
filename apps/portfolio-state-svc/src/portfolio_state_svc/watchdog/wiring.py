"""Production wiring for WatchdogDeps."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import (
    async_sessionmaker,
    create_async_engine,
)

from platform_config.settings import PlatformSettings
from portfolio_state_svc.watchdog.cooldown import CloseCooldown
from portfolio_state_svc.watchdog.readers import (
    cumulative_realized_pnl_by_strategy,
    degraded_strategies,
    open_positions,
    paper_position_drift_count,
    update_position_trailing_state,
    watchdog_pnl_anchors_by_strategy,
)
from portfolio_state_svc.watchdog.risk_client import RiskEngineClient
from portfolio_state_svc.watchdog.scheduler import WatchdogDeps

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable
    from datetime import datetime

    from sqlalchemy.ext.asyncio import (
        AsyncEngine,
        AsyncSession,
    )

    from platform_config import NatsBus
    from platform_events.envelope import EventEnvelope
    from portfolio_state_svc.config import PortfolioStateSettings


def build_default_watchdog_deps(
    settings: PortfolioStateSettings,
    *,
    clock: Callable[[], datetime],
    nats_bus: NatsBus | None = None,
) -> tuple[WatchdogDeps, AsyncEngine]:
    base = PlatformSettings()
    db_url = base.database_url
    if db_url.startswith("postgresql://"):
        db_url = db_url.replace("postgresql://", "postgresql+asyncpg://", 1)

    engine = create_async_engine(db_url, pool_pre_ping=True)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def db_session_factory() -> AsyncIterator[AsyncSession]:
        async with session_maker() as session:
            yield session

    risk_client: RiskEngineClient | None = None
    nats_publish: Callable[[str, EventEnvelope], Awaitable[None]] | None = None

    # Either close gate needs the same two collaborators: the risk engine to
    # approve the flatten and NATS to publish it. Wiring only on the blanket
    # flag left protective closes detected-but-never-published.
    close_enabled = settings.watchdog_auto_close_enabled or settings.watchdog_protective_close_enabled
    if close_enabled and nats_bus is not None:
        risk_client = RiskEngineClient(
            base_url=settings.watchdog_risk_engine_url,
            timeout_seconds=settings.watchdog_risk_engine_timeout_seconds,
        )

        async def _publish(subject: str, envelope: EventEnvelope) -> None:
            await nats_bus.publish_event(subject, envelope)

        nats_publish = _publish

    deps = WatchdogDeps(
        db_session_factory=db_session_factory,
        open_positions=open_positions,
        degraded_strategies=degraded_strategies,
        cumulative_realized_pnl=cumulative_realized_pnl_by_strategy,
        watchdog_pnl_anchors=watchdog_pnl_anchors_by_strategy,
        clock=clock,
        risk_client=risk_client,
        nats_publish=nats_publish,
        paper_drift_count=paper_position_drift_count,
        update_position_trailing_state=update_position_trailing_state,
        close_cooldown=CloseCooldown(),
    )
    return deps, engine
