"""Portfolio State Service -- core business logic.

Subscribes to position and balance events from NATS, maintains canonical
portfolio state in PostgreSQL, computes analytics periodically, and
publishes PortfolioAnalyticsUpdatedPayload events.

This service is the SINGLE OWNER of portfolio state. All other services
must query this service (via HTTP or NATS) for position and balance data.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import UTC
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import and_, case, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from platform_config import get_clock, get_nats, get_session
from platform_events.envelope import EventEnvelope
from platform_events.outbox import OutboxEvent, enqueue_events
from platform_events.payloads.portfolio import (
    BalanceUpdatedPayload,
    PortfolioAnalyticsUpdatedPayload,
    PositionUpdatedPayload,
)
from platform_events.subjects import Subjects
from platform_models.venue import venue_for_symbol
from platform_observability import get_logger
from platform_observability.metrics import portfolio_drawdown, portfolio_equity
from platform_risk.portfolio import PortfolioAnalytics
from portfolio_state_svc.analytics import PortfolioAnalyticsComputer
from portfolio_state_svc.models import (
    AllocationState,
    PortfolioBalance,
    PortfolioPosition,
    PortfolioSnapshot,
)
from portfolio_state_svc.outbox import PortfolioEventOutbox
from portfolio_state_svc.watchdog.trailing import (
    initialize_trailing_state,
    reanchor_atr_trailing_state,
)

if TYPE_CHECKING:
    import redis.asyncio as aioredis

    from portfolio_state_svc.config import PortfolioStateSettings

logger = get_logger(__name__)

_ZERO = Decimal("0")
_INITIAL_EQUITY = Decimal("100000")
_ANALYTICS_CACHE_KEY = "portfolio:analytics:{env}"
# Shared upsert for portfolio.position_checkpoints — used by both
# reconcile_to_exchange (source='reconcile') and refresh_checkpoints
# (source='periodic'). One current checkpoint per (env, venue, symbol, strategy);
# live-execution-svc's aggregator anchors to it and replays only newer fills.
# Venue is part of the key (V3) because a checkpoint is exchange-verified truth
# about ONE exchange — anchoring two venues to a shared row would have each
# venue's reconcile overwrite the other's anchor.
_CHECKPOINT_UPSERT_SQL = text(
    """
    INSERT INTO portfolio.position_checkpoints
        (environment, venue, symbol, strategy_id, as_of, side, quantity, avg_entry_price, realized_pnl, source)
    VALUES (:env, :venue, :sym, :sid, :as_of, :side, :qty, :avg, :rpnl, :source)
    ON CONFLICT (environment, venue, symbol, strategy_id) DO UPDATE SET
        as_of = EXCLUDED.as_of,
        side = EXCLUDED.side,
        quantity = EXCLUDED.quantity,
        avg_entry_price = EXCLUDED.avg_entry_price,
        realized_pnl = EXCLUDED.realized_pnl,
        source = EXCLUDED.source
    """
)
_Environment = Literal["live", "paper", "backtest", "shadow"]


def _maybe_build_trailing_state(
    data: PositionUpdatedPayload,
    *,
    now_iso: str,
) -> dict[str, Any] | None:
    """Build initial trailing_stop_state from an OPEN event, or return None.

    Returns None when:
      - side == 'flat' (close event)
      - exit_method is None or doesn't start with 'trailing'
      - the event carries no usable trail distance — neither
        ``trail_distance_bps`` nor a complete ``trail_atr_mult`` +
        ``atr_at_entry`` pair (incomplete config)
    """
    if data.side == "flat":
        return None
    if not data.exit_method or not data.exit_method.startswith("trailing"):
        return None
    has_bps = data.trail_distance_bps is not None
    has_atr = data.trail_atr_mult is not None and data.atr_at_entry is not None
    if not has_bps and not has_atr:
        return None
    return initialize_trailing_state(
        side=data.side,  # type: ignore[arg-type]
        entry_price=data.entry_price,
        atr=data.atr_at_entry,
        trail_atr_mult=float(data.trail_atr_mult) if data.trail_atr_mult is not None else None,
        trail_distance_bps=data.trail_distance_bps,
        now_iso=now_iso,
    )


# Trading environments this service mirrors into ``portfolio.positions`` and
# ``portfolio.balances``. The ``environment`` column on those tables already
# segregates rows per env, and the position/balance event handlers route by
# the event payload's env (not the service's local config), so subscribing
# to multiple envs is correct and idempotent. Watchdog scans across envs,
# so paper rows must stay current even when the service's primary
# ``trading_env`` is ``live``. See
# docs/runbooks/supervised-testnet-run-3-relaxed-caps.md §F1 for the
# regression that motivated this fix (paper rows went stale for hours when
# ``PORTFOLIO_STATE_TRADING_ENV=live``, watchdog read the stale state and
# emitted close intents that doubled the position in paper-execution-svc).
_MIRRORED_ENVS: tuple[_Environment, ...] = ("live", "paper")


class PortfolioStateService:
    """Subscribes to position/balance events and maintains canonical state.

    Lifecycle:
      1. start() -- subscribe to NATS subjects, begin analytics loop
      2. Event handlers upsert positions and balances into PostgreSQL
      3. Analytics loop (every N seconds) recomputes, publishes, snapshots
      4. stop() -- cancel the analytics loop task
    """

    def __init__(
        self,
        settings: PortfolioStateSettings,
        redis_client: aioredis.Redis | None = None,
    ) -> None:
        self._settings = settings
        self._redis = redis_client
        self._computer = PortfolioAnalyticsComputer()
        self._analytics_task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        """Subscribe to NATS events and start the analytics loop.

        Subscribes to position+balance subjects for every env in
        ``_MIRRORED_ENVS`` (live AND paper). Each env keeps its own
        durable consumer so backlogs flow independently. The handlers
        route by the event payload's env, so the service correctly
        upserts the right row regardless of which subscription
        delivered the message.

        ``self._settings.trading_env`` still scopes the analytics loop
        and the initial-balance bootstrap to a single primary env;
        subscriptions are intentionally broader than that.
        """
        bus = get_nats()

        for mirror_env in _MIRRORED_ENVS:
            position_subject = f"portfolio.{mirror_env}.position.updated.>"
            await bus.subscribe(
                position_subject,
                durable=f"portfolio-state-positions-{mirror_env}",
                handler=self._handle_position_event,
                stream="PORTFOLIO",
            )
            logger.info(
                "subscribed_to_positions",
                subject=position_subject,
                env=mirror_env,
            )

            balance_subject = Subjects.BALANCE_UPDATED.format(env=mirror_env)
            await bus.subscribe(
                balance_subject,
                durable=f"portfolio-state-balance-{mirror_env}",
                handler=self._handle_balance_event,
                stream="PORTFOLIO",
            )
            logger.info(
                "subscribed_to_balance",
                subject=balance_subject,
                env=mirror_env,
            )

            await self._ensure_initial_balance(mirror_env)

        # Start the periodic analytics computation loop
        self._running = True
        self._analytics_task = asyncio.create_task(
            self._analytics_loop(),
            name="portfolio-analytics-loop",
        )
        logger.info(
            "portfolio_state_service_started",
            environment=self._settings.trading_env,
            mirrored_envs=list(_MIRRORED_ENVS),
            analytics_interval_s=self._settings.snapshot_interval_s,
        )

    async def stop(self) -> None:
        """Stop the analytics loop gracefully."""
        self._running = False
        if self._analytics_task is not None:
            self._analytics_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._analytics_task
            self._analytics_task = None
        logger.info("portfolio_state_service_stopped")

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    async def _handle_position_event(self, payload: dict[str, Any]) -> None:
        """Handle a position updated event -- upsert the canonical position row.

        Barrier-state lifecycle (kill-and-resurrect-loop fix, 2026-05-09):

        * OPEN events with a non-null ``barrier_state`` REFRESH the persisted
          barrier_state — even if a stale barrier_state survives on the row
          from a prior position cycle. Pre-fix the upsert preserved
          barrier_state on conflict, so a strategy that opened with one
          barrier (or a synthetic operator backfill like PR #127's
          ``max_holding_bars=1``) and then closed-and-reopened would carry
          the OLD barrier into the NEW position. momentum-btc-v2 cycled
          ~70 orders overnight under this exact pattern.
        * MODIFY events (side != flat but the row already non-flat) leave
          barrier_state alone. live-exec / paper-exec emit None for
          barrier_state on modifies, and the row's existing barrier is
          canonical for that position's lifetime.
        * CLOSE events leave barrier_state alone for audit. The row goes
          to side='flat' and the watchdog filters it out anyway.

        ``opened_at_iso`` is appended on opens so the Day-4 watchdog
        time-barrier rule can compare against (now - opened_at_iso) /
        bar_interval_seconds.
        """
        try:
            # Unwrap envelope if present
            event_payload = payload.get("payload", payload)
            data = PositionUpdatedPayload.model_validate(event_payload)
        except Exception as exc:
            logger.error("position_event_parse_error", error=str(exc), raw=str(payload)[:500])
            return

        clock = get_clock()
        now = clock.now()

        # Multi-venue V3: attribute the position to a venue before writing it.
        # An event that names one is authoritative; one that does not is a
        # pre-schema-1.3 event, which implicitly meant the legacy venue. Symbol
        # shape still wins for equities — a plain ticker can only be the equity
        # venue, whatever the crypto default is.
        venue = data.venue or venue_for_symbol(data.symbol, crypto_default=self._settings.default_venue)

        # Build barrier_state for the event. Non-None ONLY on opens with
        # a non-null upstream barrier_state. On closes / modifies / opens
        # with a NULL upstream barrier this is None and the SQL guard
        # below preserves the existing row value.
        capture_barrier_state: dict[str, Any] | None = None
        if data.side != "flat" and data.barrier_state is not None:
            capture_barrier_state = {**data.barrier_state, "opened_at_iso": now.isoformat()}

        # Phase 2 (order-management) — initialize trailing_stop_state on
        # OPEN events whose intent declared a trailing exit_method.
        capture_trailing_stop_state = _maybe_build_trailing_state(data, now_iso=now.isoformat())

        async with get_session() as session:
            insert_stmt = pg_insert(PortfolioPosition).values(
                environment=data.environment,
                venue=venue,
                symbol=data.symbol,
                strategy_id=data.strategy_id,
                side=data.side,
                quantity=float(data.quantity),
                avg_entry_price=float(data.entry_price),
                current_price=float(data.current_price),
                unrealized_pnl=float(data.unrealised_pnl),
                realized_pnl=float(data.realised_pnl),
                opened_at=now if data.side != "flat" else None,
                barrier_state=capture_barrier_state,
                trailing_stop_state=capture_trailing_stop_state,
                exit_method=data.exit_method,
                updated_at=now,
            )
            stmt = insert_stmt.on_conflict_do_update(
                constraint="uq_portfolio_pos",
                set_={
                    "side": data.side,
                    "quantity": float(data.quantity),
                    "avg_entry_price": float(data.entry_price),
                    "current_price": float(data.current_price),
                    "unrealized_pnl": float(data.unrealised_pnl),
                    "realized_pnl": float(data.realised_pnl),
                    "updated_at": now,
                    # opened_at tracks the CURRENT leg: reset to the fresh open
                    # time on a flat→open transition, preserve on modify/close.
                    # Same conditional-refresh contract as barrier_state below.
                    # Without this, opened_at froze at the first-ever open, so the
                    # watchdog stale_position rule (age = now - opened_at vs
                    # max_position_age_hours=168h) fired on freshly-reopened
                    # positions whose column read days old → kill-and-resurrect
                    # churn (tsmom SOL/BTC ~16s open/close, 2026-05-25). Sister
                    # bug to the 2026-05-09 barrier_state carry.
                    "opened_at": case(
                        (
                            and_(
                                insert_stmt.excluded.side != "flat",
                                PortfolioPosition.side == "flat",
                            ),
                            insert_stmt.excluded.opened_at,
                        ),
                        else_=PortfolioPosition.opened_at,
                    ),
                    # A flat row is opening: whatever the event carries wins,
                    # INCLUDING nothing. Anything else preserves the open-time
                    # value, so a modify or close cannot wipe the barriers the
                    # position was opened with and the HWM survives across
                    # fills.
                    #
                    # The "including nothing" is the part that was missing.
                    # This used to additionally require the incoming
                    # barrier_state to be non-null, which meant a fresh open
                    # with NO protection preserved the PREVIOUS position's —
                    # the row is keyed per (env, venue, symbol, strategy) and
                    # is reused across cycles, so an operator placing a plain
                    # manual buy silently inherited the stop, target and
                    # trailing stop of their last trade on that pair. Observed
                    # 2026-08-23: an unprotected buy came back carrying
                    # SL 72219.29 / TP 83622.33 / 250 bps trail from the trade
                    # before it, with the trail live and tracking.
                    #
                    # Only rows that are currently flat change behaviour here;
                    # an open position's state is untouched either way.
                    "barrier_state": case(
                        (
                            PortfolioPosition.side == "flat",
                            insert_stmt.excluded.barrier_state,
                        ),
                        else_=PortfolioPosition.barrier_state,
                    ),
                    "trailing_stop_state": case(
                        (
                            PortfolioPosition.side == "flat",
                            insert_stmt.excluded.trailing_stop_state,
                        ),
                        else_=PortfolioPosition.trailing_stop_state,
                    ),
                    # exit_method is a simple label — safe plain overwrite on
                    # every event (harmless on modify/close since it's the
                    # same value that arrived at open).
                    "exit_method": data.exit_method,
                },
            )
            await session.execute(stmt)

        logger.debug(
            "position_upserted",
            symbol=data.symbol,
            strategy_id=data.strategy_id,
            side=data.side,
            quantity=str(data.quantity),
            has_barrier_state=capture_barrier_state is not None,
            has_trailing_state=capture_trailing_stop_state is not None,
            exit_method=data.exit_method,
        )

    async def _handle_balance_event(self, payload: dict[str, Any]) -> None:
        """Handle a balance updated event -- upsert the canonical balance row."""
        try:
            event_payload = payload.get("payload", payload)
            data = BalanceUpdatedPayload.model_validate(event_payload)
        except Exception as exc:
            logger.error("balance_event_parse_error", error=str(exc), raw=str(payload)[:500])
            return

        clock = get_clock()
        now = clock.now()

        async with get_session() as session:
            # Fetch existing balance to track peak equity
            result = await session.execute(
                select(PortfolioBalance).where(
                    PortfolioBalance.environment == data.environment,
                )
            )
            existing = result.scalar_one_or_none()

            new_equity = float(data.total_equity)
            peak = new_equity

            if existing is not None:
                peak = max(float(existing.peak_equity), new_equity)
                existing.total_equity = new_equity
                existing.available_balance = float(data.available_balance)
                existing.margin_used = float(data.margin_used)
                existing.unrealized_pnl = float(data.unrealised_pnl)
                existing.realized_pnl_today = float(data.realised_pnl_today)
                existing.peak_equity = peak
                existing.updated_at = now
            else:
                balance = PortfolioBalance(
                    environment=data.environment,
                    total_equity=new_equity,
                    available_balance=float(data.available_balance),
                    margin_used=float(data.margin_used),
                    unrealized_pnl=float(data.unrealised_pnl),
                    realized_pnl_today=float(data.realised_pnl_today),
                    peak_equity=peak,
                    updated_at=now,
                )
                session.add(balance)

        logger.debug(
            "balance_updated",
            environment=data.environment,
            equity=str(data.total_equity),
            available=str(data.available_balance),
        )

    # ------------------------------------------------------------------
    # Analytics loop
    # ------------------------------------------------------------------

    async def _analytics_loop(self) -> None:
        """Periodically recompute and publish portfolio analytics for every
        mirrored env.

        Pre-fix this loop computed analytics ONLY for ``self._settings.trading_env``
        — paper analytics were dark while running with ``trading_env=live`` and
        vice-versa. portfolio.positions and portfolio.balances are keyed by env,
        so per-env computation is the correct shape; the single-env scope was
        a vestige of the same single-env bug that PR #129 fixed at the
        subscription layer.
        """
        clock = get_clock()
        interval = self._settings.snapshot_interval_s

        while self._running:
            try:
                await clock.sleep(interval)
                if not self._running:
                    break

                for env in _MIRRORED_ENVS:
                    await self._compute_and_publish_analytics_for_env(env)

            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("analytics_loop_error", error=str(exc), exc_info=True)
                # Continue running; transient errors should not kill the loop
                await clock.sleep(5)

    async def _compute_and_publish_analytics_for_env(self, env: _Environment) -> None:
        """One-env analytics tick: mark-to-market open positions, then
        read positions+balance, compute, persist, cache, publish Prometheus
        metrics. Errors here are logged and swallowed so a failure on one
        env doesn't take down the other."""
        try:
            # Mark-to-market BEFORE we read positions for analytics so the
            # snapshot reflects current prices, not stale entry prices.
            # Closes the gap flagged in PR #127's commit message:
            # ``current_price`` was previously updated only on fills, so
            # SL/TP barriers in the watchdog could not trigger between
            # fills. With per-tick MtM, current_price tracks 1m candle
            # closes — fresh enough for the 60s watchdog cadence.
            await self._mark_to_market_positions(env)

            positions = await self.get_positions(env)
            balance = await self._get_balance(env)

            if balance is None:
                logger.debug("analytics_loop_skip_no_balance", environment=env)
                return

            analytics = self._computer.compute(positions, balance)

            # Save snapshot + enqueue analytics event atomically.
            # A single transaction means downstream services never
            # observe a snapshot row without the matching event and
            # never see the event without the snapshot landing.
            await self._persist_analytics(analytics, balance, env)

            # Cache analytics in Redis (best-effort, not in the tx).
            await self._cache_analytics(analytics, env)

            # Update Prometheus metrics
            equity = float(balance.total_equity)
            peak = float(balance.peak_equity)
            portfolio_equity.labels(environment=env).set(equity)
            drawdown = ((peak - equity) / peak * 100.0) if peak > 0 else 0.0
            portfolio_drawdown.labels(environment=env).set(drawdown)

            logger.debug(
                "analytics_computed",
                environment=env,
                gross_exposure=str(analytics.gross_exposure),
                net_exposure=str(analytics.net_exposure),
                active_positions=analytics.active_positions,
                hhi=round(analytics.concentration_hhi, 4),
            )
        except Exception as exc:  # noqa: BLE001
            # Per-env isolation: don't let one env's failure block the other.
            logger.error(
                "analytics_loop_env_error",
                environment=env,
                error=str(exc),
                exc_info=True,
            )

    async def _mark_to_market_positions(self, environment: _Environment) -> None:
        """Refresh ``current_price`` and recompute ``unrealized_pnl`` on every
        open ``portfolio.positions`` row for this env, using the most recent
        1m candle close price from ``market_data.candles``.

        Architecturally, current_price is owned by the execution service
        (live-execution-svc / paper-execution-svc) and refreshed via
        ``position.updated`` events on each fill. That works for fill-driven
        marks but goes stale between fills — the watchdog can't enforce
        SL/TP barriers on stale prices. This periodic MtM closes that gap.

        Uses 1m candles (freshness < 60s, matching the watchdog cadence).
        Pairs without a recent 1m candle are not updated. Errors are
        logged + swallowed; the next tick retries.

        Architectural follow-up: ideally live/paper-exec own this loop and
        publish refreshed ``position.updated`` events; portfolio-state-svc
        would consume them via the existing subscriber. Tactical placement
        here because the loop already exists and adding a publish path to
        execution services is a multi-service change.
        """
        from sqlalchemy import text

        try:
            async with get_session() as session:
                await session.execute(
                    text(
                        """
                        WITH latest_prices AS (
                            SELECT DISTINCT ON (symbol) symbol, close AS price
                            FROM market_data.candles
                            WHERE interval = '1m'
                              AND close_time > NOW() - INTERVAL '10 minutes'
                            ORDER BY symbol, close_time DESC
                        )
                        UPDATE portfolio.positions p
                        SET current_price = lp.price,
                            unrealized_pnl = (lp.price - p.avg_entry_price)
                                              * p.quantity
                                              * CASE WHEN p.side = 'long' THEN 1
                                                     WHEN p.side = 'short' THEN -1
                                                     ELSE 0 END,
                            updated_at = NOW()
                        FROM latest_prices lp
                        WHERE p.symbol = lp.symbol
                          AND p.environment = :env
                          AND p.side != 'flat'
                          AND p.quantity > 0
                          AND p.current_price != lp.price
                        """
                    ),
                    {"env": environment},
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "mark_to_market_failed",
                environment=environment,
                error=str(exc),
            )

    async def _persist_analytics(
        self,
        analytics: PortfolioAnalytics,
        balance: PortfolioBalance,
        environment: _Environment,
    ) -> None:
        """Save a snapshot and enqueue the analytics event atomically.

        Both the ``portfolio.snapshots`` INSERT and the
        ``portfolio.event_outbox`` INSERT happen in the same session;
        the commit at ``async with`` exit is the single point of
        durability. If it succeeds, the dispatcher will eventually
        publish to NATS. If it fails, neither side lands and the next
        tick re-computes from fresh state.

        We deliberately do NOT publish to NATS directly from here —
        that's the dispatcher's job. Trying to publish inline would
        re-introduce the silent-drop failure the outbox was added to
        fix.
        """
        try:
            now = get_clock().now()
            event = self._build_analytics_event(analytics, environment)
            async with get_session() as session:
                snapshot = PortfolioSnapshot(
                    environment=environment,
                    total_equity=float(balance.total_equity),
                    available_balance=float(balance.available_balance),
                    unrealized_pnl=float(balance.unrealized_pnl),
                    gross_exposure=float(analytics.gross_exposure),
                    net_exposure=float(analytics.net_exposure),
                    concentration_hhi=analytics.concentration_hhi,
                    active_positions=analytics.active_positions,
                    active_strategies=analytics.active_strategies,
                    snapshot_at=now,
                )
                session.add(snapshot)
                enqueue_events(session, PortfolioEventOutbox, [event])
        except Exception as exc:
            logger.warning(
                "analytics_persist_failed",
                error=str(exc),
                environment=environment,
            )

    @staticmethod
    def _build_analytics_event(
        analytics: PortfolioAnalytics,
        environment: _Environment,
    ) -> OutboxEvent:
        """Build a ``portfolio.analytics.updated`` outbox row.

        Pure — no I/O, no session access — so it's safe to call from
        within the session scope. The returned event is appended to
        the outbox via :func:`platform_events.outbox.enqueue_events`.
        """
        payload = PortfolioAnalyticsUpdatedPayload(
            gross_exposure=analytics.gross_exposure,
            net_exposure=analytics.net_exposure,
            long_exposure=analytics.long_exposure,
            short_exposure=analytics.short_exposure,
            net_exposure_ratio=Decimal(str(analytics.net_exposure_ratio)),
            concentration_hhi=Decimal(str(analytics.concentration_hhi)),
            max_asset_weight=Decimal(str(analytics.max_asset_weight)),
            correlation_avg=analytics.correlation_avg,
            estimated_var_1d=analytics.estimated_var_1d,
            active_strategies=analytics.active_strategies,
            active_positions=analytics.active_positions,
            hedge_count=analytics.hedge_count,
            hedge_ratio=Decimal(str(analytics.hedge_ratio)),
            total_hedge_cost_24h=analytics.total_hedge_cost_24h,
            environment=environment,
            computed_at=analytics.computed_at,
        )
        envelope = EventEnvelope.create(
            event_type="portfolio.analytics.updated",
            source="portfolio-state-svc",
            environment=environment,
            payload=payload.model_dump(),
        )
        subject = Subjects.PORTFOLIO_ANALYTICS.format(env=environment)
        return OutboxEvent(
            subject=subject,
            event_type="portfolio.analytics.updated",
            envelope=envelope.model_dump(mode="json"),
            aggregate_id=environment,
        )

    async def _cache_analytics(
        self,
        analytics: PortfolioAnalytics,
        environment: str,
    ) -> None:
        """Cache the analytics payload in Redis for fast HTTP reads."""
        if self._redis is None:
            return
        try:
            key = _ANALYTICS_CACHE_KEY.format(env=environment)
            data = analytics.model_dump(mode="json")
            await self._redis.set(
                key,
                json.dumps(data, default=str),
                ex=self._settings.analytics_cache_ttl_s,
            )
        except Exception as exc:
            logger.warning("analytics_cache_failed", error=str(exc))

    # ------------------------------------------------------------------
    # Query methods (called by HTTP routes)
    # ------------------------------------------------------------------

    async def get_equity(self, environment: str = "paper") -> Decimal:
        """Get current equity for the given environment."""
        balance = await self._get_balance(environment)
        if balance is None:
            return _INITIAL_EQUITY
        return Decimal(str(balance.total_equity))

    async def get_positions(
        self,
        environment: str = "paper",
        *,
        symbol: str | None = None,
        strategy_id: str | None = None,
    ) -> list[PortfolioPosition]:
        """Get current positions, optionally filtered by symbol/strategy."""
        async with get_session() as session:
            query = select(PortfolioPosition).where(
                PortfolioPosition.environment == environment,
            )
            if symbol is not None:
                query = query.where(PortfolioPosition.symbol == symbol)
            if strategy_id is not None:
                query = query.where(PortfolioPosition.strategy_id == strategy_id)

            query = query.order_by(
                PortfolioPosition.symbol,
                PortfolioPosition.strategy_id,
            )
            result = await session.execute(query)
            return list(result.scalars().all())

    async def get_balance(self, environment: str = "paper") -> PortfolioBalance | None:
        """Get current balance for the given environment (public wrapper)."""
        return await self._get_balance(environment)

    async def get_analytics(self, environment: str = "paper") -> PortfolioAnalytics:
        """Get current portfolio analytics.

        Attempts to read from Redis cache first, falls back to
        live computation if cache is unavailable.
        """
        # Try Redis cache
        if self._redis is not None:
            try:
                key = _ANALYTICS_CACHE_KEY.format(env=environment)
                cached = await self._redis.get(key)
                if cached is not None:
                    data = json.loads(cached)
                    return PortfolioAnalytics.model_validate(data)
            except Exception as exc:
                logger.debug("analytics_cache_read_failed", error=str(exc))

        # Fall back to live computation
        positions = await self.get_positions(environment)
        balance = await self._get_balance(environment)
        if balance is None:
            return PortfolioAnalytics(computed_at=get_clock().now())
        return self._computer.compute(positions, balance)

    async def get_allocation_states(
        self,
        environment: str = "paper",
    ) -> list[AllocationState]:
        """Get all allocation states for the given environment."""
        async with get_session() as session:
            query = (
                select(AllocationState)
                .where(AllocationState.environment == environment)
                .order_by(AllocationState.strategy_id)
            )
            result = await session.execute(query)
            return list(result.scalars().all())

    async def update_allocation(
        self,
        environment: str,
        strategy_id: str,
        allocated_weight: float,
        max_weight: float | None = None,
    ) -> AllocationState:
        """Upsert an allocation state for a strategy."""
        clock = get_clock()
        now = clock.now()

        async with get_session() as session:
            result = await session.execute(
                select(AllocationState).where(
                    AllocationState.environment == environment,
                    AllocationState.strategy_id == strategy_id,
                )
            )
            existing = result.scalar_one_or_none()

            if existing is not None:
                existing.allocated_weight = allocated_weight
                if max_weight is not None:
                    existing.max_weight = max_weight
                existing.updated_at = now
                await session.flush()
                return existing

            allocation = AllocationState(
                environment=environment,
                strategy_id=strategy_id,
                allocated_weight=allocated_weight,
                current_weight=0.0,
                max_weight=max_weight if max_weight is not None else 0.1,
                updated_at=now,
            )
            session.add(allocation)
            await session.flush()
            return allocation

    async def get_snapshots(
        self,
        environment: str = "paper",
        *,
        limit: int = 100,
        from_dt: str | None = None,
        to_dt: str | None = None,
    ) -> list[PortfolioSnapshot]:
        """Get historical portfolio snapshots with optional time range."""
        from datetime import datetime

        async with get_session() as session:
            query = select(PortfolioSnapshot).where(
                PortfolioSnapshot.environment == environment,
            )

            if from_dt is not None:
                try:
                    dt = datetime.fromisoformat(from_dt)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=UTC)
                    query = query.where(PortfolioSnapshot.snapshot_at >= dt)
                except ValueError:
                    pass

            if to_dt is not None:
                try:
                    dt = datetime.fromisoformat(to_dt)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=UTC)
                    query = query.where(PortfolioSnapshot.snapshot_at <= dt)
                except ValueError:
                    pass

            query = query.order_by(PortfolioSnapshot.snapshot_at.desc()).limit(limit)
            result = await session.execute(query)
            return list(result.scalars().all())

    async def reset_portfolio(self, environment: str = "paper") -> None:
        """Reset portfolio to initial state: 100k balance, no positions.

        Used for paper trading resets and testing.

        2026-05-12 incident fix (Phase C4 — split-brain): for
        ``environment='paper'`` this method NOW also clears the
        mirror tables in the ``trading`` schema
        (``trading.paper_balances``, ``trading.paper_positions``)
        in the same transaction. Pre-fix behavior left
        ``trading.paper_*`` populated after a reset, causing the
        observed $1.13M discrepancy between ``portfolio.balances``
        (post-reset $100k) and ``trading.paper_balances`` (pre-reset
        $1.23M) that triggered the audit. The two schemas are now
        kept in sync.

        For ``environment='live'`` the trading-schema bridge does not
        apply (the equivalent live tables are
        ``live_execution.orders`` / ``portfolio.positions`` and live
        positions must NOT be cleared via a reset — they reflect real
        exchange state).
        """
        clock = get_clock()
        now = clock.now()
        initial = float(_INITIAL_EQUITY)

        async with get_session() as session:
            # Reset balance
            result = await session.execute(
                select(PortfolioBalance).where(
                    PortfolioBalance.environment == environment,
                )
            )
            balance = result.scalar_one_or_none()
            if balance is not None:
                balance.total_equity = initial
                balance.available_balance = initial
                balance.margin_used = 0.0
                balance.unrealized_pnl = 0.0
                balance.realized_pnl_today = 0.0
                balance.peak_equity = initial
                balance.updated_at = now
            else:
                session.add(
                    PortfolioBalance(
                        environment=environment,
                        total_equity=initial,
                        available_balance=initial,
                        margin_used=0.0,
                        unrealized_pnl=0.0,
                        realized_pnl_today=0.0,
                        peak_equity=initial,
                        updated_at=now,
                    )
                )

            # Close all positions: set to flat AND zero out PnL fields.
            # ``realized_pnl`` was previously left untouched, so a paper
            # reset zeroed the balance but the cumulative realized PnL
            # on the position rows survived (e.g. -$187k from the
            # 2026-05-08 drift incident persisted across resets, making
            # the per-strategy PnL summary wildly inconsistent with the
            # $100k balance). Reset means a clean slate — every PnL
            # accumulator on the position rows zeroes out alongside the
            # balance reset.
            pos_result = await session.execute(
                select(PortfolioPosition).where(
                    PortfolioPosition.environment == environment,
                )
            )
            for pos in pos_result.scalars().all():
                pos.side = "flat"
                pos.quantity = 0.0
                pos.unrealized_pnl = 0.0
                pos.realized_pnl = 0.0
                pos.barrier_state = None
                pos.updated_at = now

            # Clear allocation state
            alloc_result = await session.execute(
                select(AllocationState).where(
                    AllocationState.environment == environment,
                )
            )
            for alloc in alloc_result.scalars().all():
                alloc.allocated_weight = 0.0
                alloc.current_weight = 0.0
                alloc.updated_at = now

            # Schema-bridge fix for the 2026-05-12 incident: paper
            # resets must also clear ``trading.paper_*`` mirrors so
            # the two paper-balance sources stay in sync. Pre-fix
            # behavior left these tables populated after a reset,
            # producing the documented $1.13M discrepancy.
            if environment == "paper":
                await session.execute(
                    text(
                        """
                        UPDATE trading.paper_balances
                        SET total_equity = :initial,
                            available_balance = :initial,
                            margin_used = 0,
                            unrealized_pnl = 0,
                            realized_pnl_today = 0,
                            peak_equity = :initial,
                            updated_at = :now
                        WHERE environment = 'paper'
                        """
                    ),
                    {"initial": initial, "now": now},
                )
                await session.execute(
                    text(
                        """
                        UPDATE trading.paper_positions
                        SET side = 'flat',
                            quantity = 0,
                            unrealized_pnl = 0,
                            realized_pnl = 0,
                            updated_at = :now
                        """
                    ),
                    {"now": now},
                )

        # Clear Redis cache
        if self._redis is not None:
            try:
                key = _ANALYTICS_CACHE_KEY.format(env=environment)
                await self._redis.delete(key)
            except Exception:
                pass

        logger.info(
            "portfolio_reset",
            environment=environment,
            initial_equity=str(_INITIAL_EQUITY),
        )

    async def reconcile_to_exchange(
        self,
        environment: str,
        *,
        total_equity: float,
        available_balance: float,
        exchange_positions: list[dict[str, Any]] | None = None,
        actor: str = "operator",
        reason: str = "",
    ) -> dict[str, int]:
        """Set canonical internal state to MATCH a provided exchange snapshot.

        Recovery primitive for internal↔exchange drift that fail-closes the
        reconciliation gate (e.g. a phantom ``portfolio.positions`` row with
        no corresponding exchange position — the 2026-06-29 testnet halt).
        Unlike :meth:`reset_portfolio` (which resets to a fixed initial equity
        and is explicitly barred from clearing live positions), this adopts the
        *actual* exchange truth:

        * internal positions whose symbol is NOT on the exchange → flattened;
        * internal positions still on the exchange → side/quantity/avg-price
          corrected to the exchange value;
        * balance set to the provided exchange equity/available.

        Safe by construction: it converges internal state TO the exchange, so it
        can only eliminate divergence, never create it. Places NO trade.

        The caller supplies a freshly-read exchange snapshot (e.g. live-execution
        ``GET /positions`` + ``/balance``); this method does not talk to the
        exchange. Operates on ``portfolio.*`` only and does NOT touch the
        ``trading.paper_*`` mirror — use :meth:`reset_portfolio` for paper.

        Returns ``{'flattened': N, 'synced': M, 'unmatched': K}``; ``unmatched``
        counts exchange positions with no internal row (cannot attribute a
        strategy_id from the exchange alone — surfaced for operator follow-up).
        """
        ex_by_symbol = {p["symbol"]: p for p in (exchange_positions or [])}
        now = get_clock().now()
        flattened = 0
        synced = 0

        async with get_session() as session:
            pos_rows = (
                (await session.execute(select(PortfolioPosition).where(PortfolioPosition.environment == environment)))
                .scalars()
                .all()
            )
            internal_symbols = {p.symbol for p in pos_rows}

            # Group internal rows by symbol. The exchange reports a per-SYMBOL
            # net position, but internal state is per-(symbol, strategy). So a
            # symbol's exchange position is attributed to a SINGLE owner row (the
            # most-recently-updated = the active trader) and the symbol's OTHER
            # rows are flattened. Without this grouping, EVERY per-strategy row
            # for the symbol gets set to the full exchange quantity — N× over-
            # stating the position (2026-06-30 incident: 5 BTC strategy rows each
            # set to the same 0.0082 short, a 5× over-statement).
            rows_by_symbol: dict[str, list[PortfolioPosition]] = {}
            for pos in pos_rows:
                rows_by_symbol.setdefault(pos.symbol, []).append(pos)

            def _flatten(pos: PortfolioPosition) -> None:
                pos.side = "flat"
                pos.quantity = 0.0
                pos.unrealized_pnl = 0.0
                pos.barrier_state = None
                pos.trailing_stop_state = None
                pos.updated_at = now

            for symbol, rows in rows_by_symbol.items():
                ex = ex_by_symbol.get(symbol)
                if ex is None:
                    # Symbol absent from the exchange → flatten every row for it.
                    for pos in rows:
                        if pos.side != "flat" or float(pos.quantity) != 0.0:
                            flattened += 1
                        _flatten(pos)
                    continue
                # Exchange holds the symbol → attribute to ONE owner row (the
                # most-recently-updated; the active trader updates on each fill),
                # flatten the rest so the per-symbol aggregate equals the exchange.
                owner = max(rows, key=lambda p: p.updated_at)
                for pos in rows:
                    if pos is owner:
                        pos.side = str(ex["side"])
                        pos.quantity = float(ex["quantity"])
                        if ex.get("avg_entry_price") is not None:
                            pos.avg_entry_price = float(ex["avg_entry_price"])
                        pos.unrealized_pnl = 0.0
                        pos.updated_at = now
                        synced += 1
                    else:
                        if pos.side != "flat" or float(pos.quantity) != 0.0:
                            flattened += 1
                        _flatten(pos)

            balance = (
                await session.execute(select(PortfolioBalance).where(PortfolioBalance.environment == environment))
            ).scalar_one_or_none()
            if balance is not None:
                balance.total_equity = float(total_equity)
                balance.available_balance = float(available_balance)
                balance.margin_used = 0.0
                balance.unrealized_pnl = 0.0
                balance.peak_equity = max(float(balance.peak_equity or 0.0), float(total_equity))
                balance.updated_at = now
            else:
                session.add(
                    PortfolioBalance(
                        environment=environment,
                        total_equity=float(total_equity),
                        available_balance=float(available_balance),
                        margin_used=0.0,
                        unrealized_pnl=0.0,
                        realized_pnl_today=0.0,
                        peak_equity=float(total_equity),
                        updated_at=now,
                    )
                )

            # Write a position checkpoint per row so live-execution-svc's
            # aggregator anchors to this exchange-verified truth and replays only
            # fills AFTER `as_of`. Without it, the next fill re-derives a stale
            # position from full order history and overwrites this reconcile
            # (RCA 2026-06-30: SOL history short 5.39 vs exchange long 6.89).
            for pos in pos_rows:
                await session.execute(
                    _CHECKPOINT_UPSERT_SQL,
                    {
                        "env": environment,
                        "venue": pos.venue,
                        "sym": pos.symbol,
                        "sid": pos.strategy_id,
                        "as_of": now,
                        "side": pos.side,
                        "qty": float(pos.quantity),
                        "avg": float(pos.avg_entry_price),
                        "rpnl": float(pos.realized_pnl),
                        "source": "reconcile",
                    },
                )

        unmatched = sorted(set(ex_by_symbol) - internal_symbols)

        if self._redis is not None:
            try:
                await self._redis.delete(_ANALYTICS_CACHE_KEY.format(env=environment))
            except Exception:
                pass

        logger.warning(
            "portfolio_reconcile_to_exchange",
            environment=environment,
            total_equity=str(total_equity),
            flattened=flattened,
            synced=synced,
            unmatched=unmatched,
            actor=actor,
            reason=reason,
        )
        return {"flattened": flattened, "synced": synced, "unmatched": len(unmatched)}

    async def refresh_checkpoints(self, environment: str, symbols: list[str] | None = None) -> dict[str, int]:
        """Re-anchor position checkpoints to the CURRENT portfolio.positions.

        Self-healing path: reconciliation-svc calls this after a clean cycle (a
        symbol with no ``position_drift`` — i.e. portfolio.positions already
        equals the exchange) so live-execution-svc's aggregator replay window
        stays short and re-anchors automatically after future external position
        changes (migrations, liquidations) WITHOUT a manual reconcile. Writes
        ``source='periodic'`` checkpoints. ``symbols`` None/empty → all symbols
        for the environment.
        """
        now = get_clock().now()
        refreshed = 0
        async with get_session() as session:
            query = select(PortfolioPosition).where(PortfolioPosition.environment == environment)
            if symbols:
                query = query.where(PortfolioPosition.symbol.in_(symbols))
            rows = (await session.execute(query)).scalars().all()
            for pos in rows:
                await session.execute(
                    _CHECKPOINT_UPSERT_SQL,
                    {
                        "env": environment,
                        "venue": pos.venue,
                        "sym": pos.symbol,
                        "sid": pos.strategy_id,
                        "as_of": now,
                        "side": pos.side,
                        "qty": float(pos.quantity),
                        "avg": float(pos.avg_entry_price),
                        "rpnl": float(pos.realized_pnl),
                        "source": "periodic",
                    },
                )
                refreshed += 1
        return {"refreshed": refreshed}

    async def reanchor_trailing_stops(
        self,
        environment: str,
        *,
        symbols: list[str] | None = None,
        atr_pct_of_entry: Decimal = Decimal("2.5"),
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Repair ATR trailing stops whose stored ATR is too small to be a stop.

        ``atr_at_entry`` is snapshotted by strategy-decision-agent. On the live
        book it landed at 0.02%-0.2% of price, so ``trail_atr_mult=2.0`` — tuned
        against the documented ``entry_price x 2.5%`` fallback — produced trails
        an order of magnitude tighter than a minute of normal movement. Those
        positions exit on noise instead of on trend. This resets the ATR to that
        fallback and recomputes the trail.

        Only ATR-based states are touched. ``trail_distance_bps`` states (the
        operator's manual orders) are proportional by construction and cannot be
        mis-scaled, so they are skipped.

        ``dry_run=True`` (the default) reports what would change and writes
        nothing — this moves live stop levels, so the caller has to ask twice.
        """
        report: list[dict[str, Any]] = []
        repaired = 0
        async with get_session() as session:
            query = select(PortfolioPosition).where(
                PortfolioPosition.environment == environment,
                PortfolioPosition.side != "flat",
                PortfolioPosition.trailing_stop_state.isnot(None),
            )
            if symbols:
                query = query.where(PortfolioPosition.symbol.in_(symbols))
            rows = (await session.execute(query)).scalars().all()
            for pos in rows:
                state = pos.trailing_stop_state
                if state is None:
                    continue
                new_state = reanchor_atr_trailing_state(
                    state=state,
                    side=pos.side,  # type: ignore[arg-type]
                    entry_price=Decimal(str(pos.avg_entry_price)),
                    current_price=Decimal(str(pos.current_price)),
                    atr_pct_of_entry=atr_pct_of_entry,
                )
                if new_state is None:
                    continue
                report.append(
                    {
                        "venue": pos.venue,
                        "symbol": pos.symbol,
                        "strategy_id": pos.strategy_id,
                        "side": pos.side,
                        "current_price": str(pos.current_price),
                        "trail_before": str(state.get("current_trail_price")),
                        "trail_after": new_state["current_trail_price"],
                        "atr_before": str(state.get("atr_at_entry")),
                        "atr_after": new_state["atr_at_entry"],
                    }
                )
                repaired += 1
                if not dry_run:
                    pos.trailing_stop_state = new_state
                    pos.updated_at = get_clock().now()
            if not dry_run:
                await session.commit()

        logger.warning(
            "trailing_stops_reanchored",
            environment=environment,
            dry_run=dry_run,
            examined=len(rows),
            repaired=repaired,
            atr_pct_of_entry=str(atr_pct_of_entry),
        )
        return {
            "dry_run": dry_run,
            "examined": len(rows),
            "repaired": repaired,
            "positions": report,
        }

    async def clear_trailing_stops(
        self,
        environment: str,
        *,
        strategy_ids: list[str] | None = None,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Drop trailing_stop_state from open positions, ending their trail.

        For retiring a trailing exit from a family that already has positions
        open. Changing ``strategy_family_defaults`` only governs what future
        intents carry — a position that opened under the old default keeps the
        trailing state persisted on its row, so without this the exit is
        removed for new positions only.

        The position keeps its ``barrier_state``: the protective stop-loss is a
        different exit and is not what is being retired here. After clearing,
        the position exits on its stop or on the strategy's own signal, which
        is what the family's backtest validates.

        ``dry_run=True`` (the default) reports what would change and writes
        nothing.
        """
        report: list[dict[str, Any]] = []
        cleared = 0
        async with get_session() as session:
            query = select(PortfolioPosition).where(
                PortfolioPosition.environment == environment,
                PortfolioPosition.side != "flat",
                PortfolioPosition.trailing_stop_state.isnot(None),
            )
            if strategy_ids:
                query = query.where(PortfolioPosition.strategy_id.in_(strategy_ids))
            rows = (await session.execute(query)).scalars().all()
            for pos in rows:
                state = pos.trailing_stop_state or {}
                report.append(
                    {
                        "venue": pos.venue,
                        "symbol": pos.symbol,
                        "strategy_id": pos.strategy_id,
                        "trail_removed": str(state.get("current_trail_price")),
                        "current_price": str(pos.current_price),
                    }
                )
                cleared += 1
                if not dry_run:
                    pos.trailing_stop_state = None
                    pos.updated_at = get_clock().now()
            if not dry_run:
                await session.commit()

        logger.warning(
            "trailing_stops_cleared",
            environment=environment,
            dry_run=dry_run,
            cleared=cleared,
            strategy_ids=strategy_ids,
        )
        return {"dry_run": dry_run, "cleared": cleared, "positions": report}

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _get_balance(self, environment: str) -> PortfolioBalance | None:
        """Fetch the balance row for an environment."""
        async with get_session() as session:
            result = await session.execute(
                select(PortfolioBalance).where(
                    PortfolioBalance.environment == environment,
                )
            )
            return result.scalar_one_or_none()

    async def _ensure_initial_balance(self, environment: str) -> None:
        """Create the initial balance row if it does not exist.

        Concurrency-safe: a single ``INSERT … ON CONFLICT (environment)
        DO NOTHING`` replaces the previous read-then-write pattern, so a
        balance event arriving on the NATS subscription between the
        read and the insert no longer triggers a UniqueViolationError
        on the unique ``environment`` constraint.

        Symptoms before this fix (observed across multiple supervised-
        testnet operator sessions): portfolio-state-svc died on
        startup whenever the PORTFOLIO JetStream had buffered balance
        events for the env it was about to bootstrap; the durable
        consumer's hydration on subscribe upserted the row in the
        ~milliseconds between ``_get_balance`` returning ``None`` and
        ``session.add`` flushing.
        """
        clock = get_clock()
        now = clock.now()
        initial = float(_INITIAL_EQUITY)

        stmt = (
            pg_insert(PortfolioBalance)
            .values(
                environment=environment,
                total_equity=initial,
                available_balance=initial,
                margin_used=0.0,
                unrealized_pnl=0.0,
                realized_pnl_today=0.0,
                peak_equity=initial,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=["environment"])
        )

        async with get_session() as session:
            result = await session.execute(stmt)
            inserted = result.rowcount or 0

        logger.info(
            "initial_balance_ensured",
            environment=environment,
            equity=str(_INITIAL_EQUITY),
            inserted=bool(inserted),
        )
