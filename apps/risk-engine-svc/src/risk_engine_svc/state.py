"""Risk state management with Redis fast path and PostgreSQL fallback.

INVARIANT: If state cannot be loaded from any source, the caller MUST
reject the trade intent. This module returns a default (restrictive)
state rather than raising, so that the engine can evaluate and reject.

The Redis cache is the primary lookup path for sub-millisecond reads.
PostgreSQL is the authoritative store and is used as a fallback when
Redis is unavailable.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any

import redis.asyncio as aioredis
from sqlalchemy import select

from platform_config import get_clock, get_session
from platform_observability import get_logger
from risk_engine_svc.models import RiskState

logger = get_logger(__name__)

# Redis key prefix for risk state
_REDIS_KEY_PREFIX = "risk:state:"


def _accumulate_daily_pnl(current: Decimal | float, delta: float) -> Decimal:
    """Accumulate a fill_pnl onto the running daily_pnl using Decimal.

    The ``daily_pnl`` column is ``NUMERIC(18, 8)`` and the Tier 1 risk gate
    makes sign-driven decisions on its running total. Plain float ``+=``
    drifts past ``1e-12`` over a few thousand fills and shifts the gate
    boundary by cents per fill. ``Decimal(str(x))`` round-trips via the
    shortest decimal representation, which is exactly what NUMERIC stores.

    Accepts ``current`` as either ``Decimal`` (typical, returned by
    SQLAlchemy from NUMERIC) or ``float`` (after a round-trip through Redis
    JSON, where Decimals serialise as floats).
    """
    current_d = current if isinstance(current, Decimal) else Decimal(str(current))
    delta_d = Decimal(str(delta))
    return current_d + delta_d


def drawdown_update(peak_equity: float, current_equity: float) -> tuple[float, float]:
    """Return ``(new_peak, drawdown_pct)`` after an equity reading.

    The peak only ratchets up; drawdown is measured from it in percent.
    With no positive peak yet there is nothing to draw down from.
    """
    peak = max(float(peak_equity), float(current_equity))
    if peak <= 0:
        return peak, 0.0
    return peak, (1.0 - float(current_equity) / peak) * 100.0


def _redis_key(environment: str) -> str:
    """Build the Redis key for a given trading environment."""
    return f"{_REDIS_KEY_PREFIX}{environment}"


def _state_to_dict(state: RiskState) -> dict[str, Any]:
    """Serialize a RiskState to a dict suitable for Redis storage."""
    return {
        "id": str(state.id),
        "environment": state.environment,
        "daily_pnl": float(state.daily_pnl),
        "daily_loss_count": state.daily_loss_count,
        "peak_equity": float(state.peak_equity),
        "current_drawdown_pct": float(state.current_drawdown_pct),
        "open_position_count": state.open_position_count,
        "gross_exposure": float(state.gross_exposure),
        "net_exposure": float(state.net_exposure),
        "kill_switch_active": state.kill_switch_active,
        "kill_switch_reason": state.kill_switch_reason,
        "kill_switch_activated_at": (
            state.kill_switch_activated_at.isoformat() if state.kill_switch_activated_at else None
        ),
        "maintenance_mode": state.maintenance_mode,
        "global_risk_multiplier": state.global_risk_multiplier,
        "disabled_symbols": state.disabled_symbols or [],
        "updated_at": state.updated_at.isoformat() if state.updated_at else None,
    }


def _dict_to_state(data: dict[str, Any]) -> RiskState:
    """Deserialize a dict from Redis back into a RiskState ORM object.

    The returned object is detached from any session — it is used
    purely as a data carrier for the risk engine evaluation.
    """
    from datetime import datetime

    state = RiskState()
    state.id = uuid.UUID(data["id"]) if data.get("id") else uuid.uuid4()
    state.environment = data["environment"]
    state.daily_pnl = data.get("daily_pnl", 0.0)
    state.daily_loss_count = data.get("daily_loss_count", 0)
    state.peak_equity = data.get("peak_equity", 0.0)
    state.current_drawdown_pct = data.get("current_drawdown_pct", 0.0)
    state.open_position_count = data.get("open_position_count", 0)
    state.gross_exposure = data.get("gross_exposure", 0.0)
    state.net_exposure = data.get("net_exposure", 0.0)
    state.kill_switch_active = data.get("kill_switch_active", False)
    state.kill_switch_reason = data.get("kill_switch_reason")
    state.kill_switch_activated_at = (
        datetime.fromisoformat(data["kill_switch_activated_at"]) if data.get("kill_switch_activated_at") else None
    )
    state.maintenance_mode = data.get("maintenance_mode", False)
    state.global_risk_multiplier = data.get("global_risk_multiplier", 1.0)
    state.disabled_symbols = data.get("disabled_symbols", [])
    state.updated_at = datetime.fromisoformat(data["updated_at"]) if data.get("updated_at") else get_clock().now()
    return state


def _default_state(environment: str) -> RiskState:
    """Create a restrictive default state for a new environment.

    DESIGN: The default state is deliberately conservative. Kill switch
    is OFF but all counters are zero, meaning most checks will pass
    for the first trade. This is intentional — the first trade should
    succeed to allow system bootstrapping.
    """
    clock = get_clock()
    state = RiskState()
    state.id = uuid.uuid4()
    state.environment = environment
    # Decimal zero (not float 0.0) keeps the ORM object's daily_pnl
    # type consistent across fresh / re-loaded / fill-updated state.
    # Float 0.0 would still be correct numerically (the accumulator
    # accepts both) but the type invariant — Decimal-internal,
    # float-only-at-boundaries — is easier to reason about when the
    # default writes Decimal too.
    state.daily_pnl = Decimal("0")
    state.daily_loss_count = 0
    state.peak_equity = 0.0
    state.current_drawdown_pct = 0.0
    state.open_position_count = 0
    state.gross_exposure = 0.0
    state.net_exposure = 0.0
    state.kill_switch_active = False
    state.kill_switch_reason = None
    state.kill_switch_activated_at = None
    state.maintenance_mode = False
    state.global_risk_multiplier = 1.0
    state.disabled_symbols = []
    state.updated_at = clock.now()
    return state


def apply_book_reset(state: RiskState, equity: float) -> None:
    """Forget the old book on ``state``: a fresh account worth ``equity``.

    Clears what describes positions and money (peak equity, drawdown, daily
    P&L and losses, exposures, the open-position count). Keeps every operator
    control: the kill switch, maintenance mode, disabled symbols and the risk
    multiplier. A reset must never lift a stop.
    """
    state.peak_equity = equity
    state.current_drawdown_pct = 0.0
    state.daily_pnl = Decimal("0")
    state.daily_loss_count = 0
    state.open_position_count = 0
    state.gross_exposure = 0.0
    state.net_exposure = 0.0
    state.updated_at = get_clock().now()


def _fail_closed_state(environment: str) -> RiskState:
    """Return a state that rejects ALL intents.

    Used when BOTH Redis and PostgreSQL are unreachable. This is the
    fail-closed safety net — no trades pass through a blind risk engine.
    """
    state = _default_state(environment)
    state.kill_switch_active = True
    state.kill_switch_reason = "FAIL_CLOSED: state storage unreachable"
    state.maintenance_mode = True
    return state


class RiskStateManager:
    """Manages risk state with Redis fast path and DB fallback.

    Read path:  Redis → PostgreSQL → default state
    Write path: PostgreSQL (authoritative) → Redis (cache)

    All writes go to PostgreSQL first, then update the Redis cache.
    This ensures consistency: if Redis diverges, the next cache miss
    will reload from the authoritative source.
    """

    def __init__(
        self,
        redis_client: aioredis.Redis | None = None,
        redis_ttl_s: int = 300,
    ) -> None:
        self._redis = redis_client
        self._redis_ttl = redis_ttl_s

    async def get_state(self, environment: str) -> RiskState:
        """Get current risk state. Returns default state if none exists.

        Lookup order: Redis cache → PostgreSQL → default state.
        Errors are logged but never raised — the caller always gets a state.
        """
        # Try Redis first
        if self._redis is not None:
            try:
                cached = await self._redis.get(_redis_key(environment))
                if cached is not None:
                    data = json.loads(cached)
                    return _dict_to_state(data)
            except Exception as exc:
                logger.warning(
                    "redis_get_failed",
                    environment=environment,
                    error=str(exc),
                )

        # Fall back to PostgreSQL
        try:
            async with get_session() as session:
                result = await session.execute(select(RiskState).where(RiskState.environment == environment))
                state = result.scalar_one_or_none()
                if state is not None:
                    # Warm the cache for next time
                    await self._cache_state(state)
                    return state
                # DB reachable but no row → bootstrap with permissive default
                # (first trade should succeed to allow system bootstrapping)
                logger.info(
                    "using_default_state",
                    environment=environment,
                    reason="No state row in PostgreSQL, bootstrapping",
                )
                return _default_state(environment)
        except Exception as exc:
            logger.warning(
                "db_get_state_failed",
                environment=environment,
                error=str(exc),
            )

        # FAIL-CLOSED: Both Redis and DB unreachable — reject everything
        logger.error(
            "state_unavailable_fail_closed",
            environment=environment,
            reason="Both Redis and PostgreSQL unreachable, activating fail-closed",
        )
        return _fail_closed_state(environment)

    async def set_exposure(
        self,
        environment: str,
        open_position_count: int,
        gross_exposure: float,
        net_exposure: float,
    ) -> None:
        """Authoritatively set the exposure aggregates for *environment*.

        Caller is the ``ExposureTracker`` which owns the per-symbol
        position book and recomputes these aggregates after every fill.
        Writing all three together keeps the gate's view internally
        consistent — there is no transient state where ``open_count`` is
        zero but ``gross_exposure`` is non-zero (or vice versa).

        Pre-existing fields (kill_switch, daily_pnl, peak_equity, …) are
        intentionally left untouched: this method is exposure-only.
        """
        clock = get_clock()
        try:
            async with get_session() as session:
                result = await session.execute(select(RiskState).where(RiskState.environment == environment))
                state = result.scalar_one_or_none()
                if state is None:
                    state = _default_state(environment)
                    session.add(state)

                state.open_position_count = open_position_count
                state.gross_exposure = gross_exposure
                state.net_exposure = net_exposure
                state.updated_at = clock.now()

                await session.flush()
                await self._cache_state(state)
        except Exception as exc:
            logger.error(
                "set_exposure_failed",
                environment=environment,
                error=str(exc),
            )

    async def update_from_fill(
        self,
        environment: str,
        fill_pnl: float,
        is_new_position: bool,
    ) -> None:
        """Update state after an order fill.

        Args:
            environment: Trading environment.
            fill_pnl: P&L impact of this fill (positive = profit).
            is_new_position: True if this fill opens a new position.
        """
        try:
            async with get_session() as session:
                result = await session.execute(select(RiskState).where(RiskState.environment == environment))
                state = result.scalar_one_or_none()
                if state is None:
                    state = _default_state(environment)
                    session.add(state)

                # Update P&L using Decimal to avoid float drift across fills.
                # The column is NUMERIC(18, 8) and the model now annotates
                # it as ``Mapped[Decimal | float]`` so the assignment is
                # type-clean (Decimal between fills, float at JSON / wire
                # boundaries). The accumulator helper accepts both input
                # types and always returns Decimal, so the value lives as
                # Decimal in the ORM object across fills — no compounding
                # float drift in the tier-1 daily_pnl gate.
                state.daily_pnl = _accumulate_daily_pnl(state.daily_pnl, fill_pnl)

                # Update loss count
                if fill_pnl < 0:
                    state.daily_loss_count = state.daily_loss_count + 1
                else:
                    state.daily_loss_count = 0

                # Update position count
                if is_new_position:
                    state.open_position_count = state.open_position_count + 1

                state.updated_at = get_clock().now()

                await session.flush()
                await self._cache_state(state)

        except Exception as exc:
            logger.error(
                "update_from_fill_failed",
                environment=environment,
                error=str(exc),
            )

    async def refresh_drawdown(self, environment: str, current_equity: float) -> None:
        """Record an equity reading: ratchet ``peak_equity`` and recompute drawdown.

        Called by ``DrawdownTracker`` on every poll. Failures are logged,
        not raised, so a bad tick never kills the poll loop.
        """
        try:
            async with get_session() as session:
                result = await session.execute(select(RiskState).where(RiskState.environment == environment))
                state = result.scalar_one_or_none()
                if state is None:
                    state = _default_state(environment)
                    session.add(state)

                peak, drawdown_pct = drawdown_update(float(state.peak_equity or 0.0), current_equity)
                state.peak_equity = peak
                state.current_drawdown_pct = drawdown_pct
                state.updated_at = get_clock().now()

                await session.flush()
                await self._cache_state(state)
        except Exception as exc:
            logger.error(
                "refresh_drawdown_failed",
                environment=environment,
                error=str(exc),
            )

    async def activate_kill_switch(self, environment: str, reason: str, activated_by: str) -> None:
        """Activate the kill switch for an environment.

        Once active, ALL trade intents are rejected until explicitly
        deactivated by an operator.
        """
        clock = get_clock()
        logger.warning(
            "kill_switch_activating",
            environment=environment,
            reason=reason,
            activated_by=activated_by,
        )
        try:
            async with get_session() as session:
                result = await session.execute(select(RiskState).where(RiskState.environment == environment))
                state = result.scalar_one_or_none()
                if state is None:
                    state = _default_state(environment)
                    session.add(state)

                state.kill_switch_active = True
                state.kill_switch_reason = f"{reason} (by {activated_by})"
                state.kill_switch_activated_at = clock.now()
                state.updated_at = clock.now()

                await session.flush()
                await self._cache_state(state)

        except Exception as exc:
            logger.error(
                "kill_switch_activation_failed",
                environment=environment,
                error=str(exc),
            )
            raise

    async def deactivate_kill_switch(self, environment: str) -> None:
        """Deactivate the kill switch for an environment."""
        logger.info("kill_switch_deactivating", environment=environment)
        try:
            async with get_session() as session:
                result = await session.execute(select(RiskState).where(RiskState.environment == environment))
                state = result.scalar_one_or_none()
                if state is None:
                    return

                state.kill_switch_active = False
                state.kill_switch_reason = None
                state.kill_switch_activated_at = None
                state.updated_at = get_clock().now()

                await session.flush()
                await self._cache_state(state)

        except Exception as exc:
            logger.error(
                "kill_switch_deactivation_failed",
                environment=environment,
                error=str(exc),
            )
            raise

    async def set_maintenance_mode(self, environment: str, active: bool) -> None:
        """Toggle maintenance mode for an environment."""
        logger.info(
            "maintenance_mode_change",
            environment=environment,
            active=active,
        )
        try:
            async with get_session() as session:
                result = await session.execute(select(RiskState).where(RiskState.environment == environment))
                state = result.scalar_one_or_none()
                if state is None:
                    state = _default_state(environment)
                    session.add(state)

                state.maintenance_mode = active
                state.updated_at = get_clock().now()

                await session.flush()
                await self._cache_state(state)

        except Exception as exc:
            logger.error(
                "maintenance_mode_change_failed",
                environment=environment,
                error=str(exc),
            )
            raise

    async def set_global_risk_multiplier(self, environment: str, multiplier: float) -> None:
        """Set the global risk multiplier for an environment.

        A multiplier < 1.0 tightens all limits; > 1.0 loosens them.
        """
        if multiplier <= 0:
            msg = "Risk multiplier must be positive"
            raise ValueError(msg)

        logger.info(
            "risk_multiplier_change",
            environment=environment,
            multiplier=multiplier,
        )
        try:
            async with get_session() as session:
                result = await session.execute(select(RiskState).where(RiskState.environment == environment))
                state = result.scalar_one_or_none()
                if state is None:
                    state = _default_state(environment)
                    session.add(state)

                state.global_risk_multiplier = multiplier
                state.updated_at = get_clock().now()

                await session.flush()
                await self._cache_state(state)

        except Exception as exc:
            logger.error(
                "risk_multiplier_change_failed",
                environment=environment,
                error=str(exc),
            )
            raise

    async def disable_symbol(self, environment: str, symbol: str) -> None:
        """Add a symbol to the disabled list for an environment."""
        logger.info(
            "symbol_disabling",
            environment=environment,
            symbol=symbol,
        )
        try:
            async with get_session() as session:
                result = await session.execute(select(RiskState).where(RiskState.environment == environment))
                state = result.scalar_one_or_none()
                if state is None:
                    state = _default_state(environment)
                    session.add(state)

                current_disabled: list[str] = list(state.disabled_symbols or [])
                if symbol not in current_disabled:
                    state.disabled_symbols = [*current_disabled, symbol]
                state.updated_at = get_clock().now()

                await session.flush()
                await self._cache_state(state)

        except Exception as exc:
            logger.error(
                "symbol_disable_failed",
                environment=environment,
                symbol=symbol,
                error=str(exc),
            )
            raise

    async def enable_symbol(self, environment: str, symbol: str) -> None:
        """Remove a symbol from the disabled list for an environment."""
        logger.info(
            "symbol_enabling",
            environment=environment,
            symbol=symbol,
        )
        try:
            async with get_session() as session:
                result = await session.execute(select(RiskState).where(RiskState.environment == environment))
                state = result.scalar_one_or_none()
                if state is None:
                    return

                current_disabled: list[str] = list(state.disabled_symbols or [])
                if symbol in current_disabled:
                    state.disabled_symbols = [s for s in current_disabled if s != symbol]
                state.updated_at = get_clock().now()

                await session.flush()
                await self._cache_state(state)

        except Exception as exc:
            logger.error(
                "symbol_enable_failed",
                environment=environment,
                symbol=symbol,
                error=str(exc),
            )
            raise

    async def reset_daily_counters(self, environment: str) -> None:
        """Reset daily counters (called by scheduler at day boundary).

        Resets: daily_pnl, daily_loss_count.
        Does NOT reset: kill switch, maintenance mode, disabled symbols.
        """
        logger.info(
            "daily_counters_resetting",
            environment=environment,
        )
        try:
            async with get_session() as session:
                result = await session.execute(select(RiskState).where(RiskState.environment == environment))
                state = result.scalar_one_or_none()
                if state is None:
                    return

                # See _default_state — Decimal zero preserves the
                # internal type invariant after the daily reset.
                state.daily_pnl = Decimal("0")
                state.daily_loss_count = 0
                state.updated_at = get_clock().now()

                await session.flush()
                await self._cache_state(state)

        except Exception as exc:
            logger.error(
                "daily_counters_reset_failed",
                environment=environment,
                error=str(exc),
            )
            raise

    async def reset_book(self, environment: str, equity: float) -> None:
        """Reset the environment's book after a paper account reset (see ``apply_book_reset``)."""
        async with get_session() as session:
            result = await session.execute(select(RiskState).where(RiskState.environment == environment))
            state = result.scalar_one_or_none()
            if state is None:
                state = _default_state(environment)
                session.add(state)
            apply_book_reset(state, equity)
            await session.flush()
            await self._cache_state(state)
        logger.info("risk_book_reset", environment=environment, equity=equity)

    async def _cache_state(self, state: RiskState) -> None:
        """Write state to Redis cache. Failures are logged, not raised."""
        if self._redis is None:
            return
        try:
            data = json.dumps(_state_to_dict(state), default=str)
            await self._redis.set(
                _redis_key(state.environment),
                data,
                ex=self._redis_ttl,
            )
        except Exception as exc:
            logger.warning(
                "redis_cache_write_failed",
                environment=state.environment,
                error=str(exc),
            )
