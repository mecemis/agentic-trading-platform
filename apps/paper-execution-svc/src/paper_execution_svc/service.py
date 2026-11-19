"""Core Paper Execution Service -- subscribes to approved intents, simulates execution."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from platform_reliability import (
    FreshnessGuard,
    IdempotencyStore,
    InMemoryIdempotencyStore,
    RetryPolicy,
    StaleDataError,
    retry_async,
)

from paper_execution_svc.config import PaperExecutionSettings
from paper_execution_svc.fill_simulator import FillSimulator, SimulatedFill
from paper_execution_svc.funding_settler import FundingSettler
from paper_execution_svc.models import PaperBalance, PaperOrder, PaperPosition
from paper_execution_svc.outbox import build_dispatcher
from paper_execution_svc.position_manager import PaperPositionManager
from paper_execution_svc.repository import (
    InMemoryPaperPositionManager,
    PaperExecutionStore,
)
from platform_config import get_clock, get_nats
from platform_events.envelope import EventEnvelope
from platform_events.outbox import OutboxEvent
from platform_events.payloads.orders import OrderCreatedPayload, OrderFilledPayload
from platform_events.payloads.portfolio import BalanceUpdatedPayload, PositionUpdatedPayload
from platform_events.subjects import Subjects
from platform_models.enums import OrderSide, TradingEnvironment
from platform_models.venue import venue_for_symbol
from platform_observability import get_logger

logger = get_logger(__name__)

_SUBSCRIBE_SUBJECT = "signals.paper.intent.approved.>"
_DURABLE_NAME = "paper-execution-svc"


class PaperExecutionService:
    """Subscribes to approved intents, simulates execution, publishes results.

    Lifecycle
    ---------
    1. ``start()`` — subscribe to ``signals.paper.intent.approved.>``
    2. On each approved intent:
       a. Create ``PaperOrder`` in DB (status=pending).
       b. Simulate fill via ``FillSimulator``.
       c. Update order with fill results (status=filled).
       d. Update position and balance via ``PaperPositionManager``.
       e. Publish OrderCreated, OrderFilled, PositionUpdated, BalanceUpdated.
    3. ``stop()`` — graceful shutdown.
    """

    def __init__(
        self,
        settings: PaperExecutionSettings,
        *,
        idempotency_store: IdempotencyStore | None = None,
        store: PaperExecutionStore | None = None,
    ) -> None:
        self._settings = settings
        self._fill_simulator = FillSimulator(
            slippage_bps=settings.slippage_bps,
            fee_rate_bps=settings.fee_rate_bps,
            fill_probability=settings.fill_probability,
            base_latency_ms=settings.simulated_latency_ms,
        )
        # Store (persistence) defaults to the durable Postgres-backed
        # PaperPositionManager. Tests and the dev fallback can inject
        # an InMemoryPaperPositionManager instead.
        self._store: PaperExecutionStore = store or PaperPositionManager()
        self._running = False
        # Outbox dispatcher. Started/stopped by ``start()`` / ``stop()``
        # when the store is durable; ``None`` when we're running on the
        # non-durable in-memory store (no outbox table to drain).
        self._dispatcher = None
        # Funding-payment settler. Credits perp-funding cash flows to
        # open paper positions every ``funding_settler_poll_interval_s``.
        # Only meaningful with a durable store (writes to the
        # ``trading.paper_funding_settlements`` ledger table); set to
        # None when running on the in-memory fallback.
        self._funding_settler: FundingSettler | None = None
        # Idempotency keyed by intent_id — any replayed intent is
        # silently dropped. TTL governs how long that dedupe window
        # lasts. SHORTCUT: in-memory store; replace with Redis-backed
        # store for multi-replica deployments.
        self._idempotency: IdempotencyStore = idempotency_store or InMemoryIdempotencyStore()
        # Retry policy for NATS publishes — publish failures must not
        # silently drop an executed fill. Bounded retries with jitter
        # plus explicit logging on every attempt. Used only for the
        # non-durable in-memory path; the durable path relies on the
        # outbox dispatcher's own backoff.
        self._publish_retry_policy = RetryPolicy(
            max_attempts=3,
            initial_delay=0.05,
            max_delay=0.5,
            backoff_factor=2.0,
            jitter=0.2,
        )
        # Freshness guard for inbound intents. A queued or replayed
        # intent older than the configured max age is rejected
        # fail-closed — executing on stale market context is a bug.
        self._intent_freshness = FreshnessGuard(
            label="approved_intent",
            max_age_seconds=settings.intent_max_age_seconds,
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Subscribe to approved intent subjects and begin processing.

        Performs a durable-state health check as the very first step.
        The check doubles as "ensure the paper balance row exists" —
        if the backing PostgreSQL is unreachable and the operator has
        explicitly opted into :attr:`PaperExecutionSettings.enable_in_memory_fallback`,
        we swap in the non-durable :class:`InMemoryPaperPositionManager`
        and log a loud ERROR so operations can see the degraded mode.

        If fallback is not enabled, the exception is re-raised and the
        service fails to start, which is the safe behaviour for any
        long-lived paper validation deployment.
        """
        bus = get_nats()

        # Durable-state health check: ensure the paper balance row
        # exists. This round-trips the DB (or the in-memory store)
        # and surfaces connectivity problems at startup rather than
        # on the first fill.
        try:
            await self._store.get_or_create_balance()
        except Exception as exc:
            if self._settings.enable_in_memory_fallback and self._store.is_durable:
                logger.error(
                    "paper_execution_durable_store_unavailable_using_in_memory_fallback",
                    error=str(exc),
                    warning=(
                        "Running with non-durable in-memory state. "
                        "Fills, positions, and balances will be LOST "
                        "on any restart. This is unsafe for long-running "
                        "paper validation."
                    ),
                )
                self._store = InMemoryPaperPositionManager()
                await self._store.get_or_create_balance()
            else:
                logger.exception(
                    "paper_execution_durable_store_unavailable",
                    error=str(exc),
                    hint=(
                        "PostgreSQL is unreachable or the paper_* "
                        "tables are missing. Run `make migrate` to "
                        "apply Alembic 0003_mvp_service_tables, or "
                        "set PAPER_EXECUTION_ENABLE_IN_MEMORY_FALLBACK=true "
                        "for a non-durable dev mode (unsafe for prod)."
                    ),
                )
                raise

        # Outbox dispatcher: only meaningful when the store persists
        # to Postgres. In the non-durable fallback we publish directly
        # from the handler (events do not survive a crash; the operator
        # opted into that trade-off by setting the fallback flag).
        if self._store.is_durable:
            self._dispatcher = build_dispatcher(bus)
            await self._dispatcher.start()
            logger.info("paper_execution_outbox_dispatcher_started")

            # Funding-payment settler. Same durability gate as the
            # outbox dispatcher — the in-memory store has no
            # ``paper_funding_settlements`` table to write to. The
            # settler runs as its own asyncio task; it shares the
            # process's DB connection pool but has its own transaction
            # boundary independent from the intent handler.
            self._funding_settler = FundingSettler(
                poll_interval_s=self._settings.funding_settler_poll_interval_s,
            )
            await self._funding_settler.start()

        await bus.subscribe(
            subject=_SUBSCRIBE_SUBJECT,
            durable=_DURABLE_NAME,
            handler=self._handle_approved_intent,
            stream="SIGNALS",
        )
        self._running = True
        logger.info(
            "paper_execution_started",
            subject=_SUBSCRIBE_SUBJECT,
            slippage_bps=self._settings.slippage_bps,
            fee_rate_bps=self._settings.fee_rate_bps,
            outbox_enabled=self._dispatcher is not None,
        )

    async def stop(self) -> None:
        """Graceful shutdown."""
        self._running = False
        if self._funding_settler is not None:
            await self._funding_settler.stop()
            self._funding_settler = None
        if self._dispatcher is not None:
            await self._dispatcher.stop()
            self._dispatcher = None
        logger.info("paper_execution_stopped")

    # ------------------------------------------------------------------
    # Intent handler
    # ------------------------------------------------------------------

    async def _handle_approved_intent(self, payload: dict[str, Any]) -> None:
        """Process a single approved intent from NATS.

        The payload is the raw dict from the EventEnvelope; the actual
        intent data lives under ``payload["payload"]`` when wrapped in
        an envelope, or directly in *payload* if the envelope is flattened.
        """
        try:
            intent = payload.get("payload", payload)
            # Distributed-tracing context (gap #2). Outgoing events
            # MUST carry the upstream envelope's trace_id so a single
            # request can be followed end-to-end through every
            # service. ``causation_id`` carries the inbound event_id
            # so tracing UIs render the parent-child link.
            upstream_trace_id = payload.get("trace_id")
            upstream_event_id = payload.get("event_id")

            intent_id: str = intent["intent_id"]
            symbol: str = intent["symbol"]
            direction: str = intent["direction"]
            strategy_id: str = intent["strategy_id"]
            quantity = Decimal(str(intent["quantity"]))
            notional_value = Decimal(str(intent.get("notional_value", "0")))

            # Idempotency: reserve the intent_id. If a duplicate arrives
            # (replay, redelivery, retry), reserve() returns False and
            # we bail out without executing twice.
            reserved = await self._idempotency.reserve(
                f"intent:{intent_id}",
                ttl_seconds=self._settings.intent_idempotency_ttl_seconds,
            )
            if not reserved:
                logger.info(
                    "intent_duplicate_skipped",
                    intent_id=intent_id,
                    symbol=symbol,
                )
                return

            # Freshness: refuse to execute on stale intents. Envelope
            # uses ``created_at`` when available; fall back to the flat
            # payload's ``created_at`` / ``timestamp`` field.
            issued_at_raw = payload.get("created_at") or intent.get("created_at") or intent.get("timestamp")
            if issued_at_raw:
                try:
                    from datetime import datetime

                    issued_at = (
                        datetime.fromisoformat(issued_at_raw) if isinstance(issued_at_raw, str) else issued_at_raw
                    )
                    self._intent_freshness.check(issued_at)
                except StaleDataError as e:
                    logger.warning(
                        "intent_stale_rejected",
                        intent_id=intent_id,
                        reason=str(e),
                    )
                    return

            logger.info(
                "intent_received",
                intent_id=intent_id,
                symbol=symbol,
                direction=direction,
                strategy_id=strategy_id,
                quantity=str(quantity),
            )

            # Map direction to order side
            order_side = self._direction_to_side(direction)

            # Use notional to derive a reference price when available
            reference_price = (notional_value / quantity) if quantity > 0 and notional_value > 0 else Decimal("0")

            order_id = f"paper-{uuid.uuid4().hex[:16]}"
            clock = get_clock()
            now = clock.now()

            # V3/0052: the intent's venue keys BOTH the order and the position.
            # Resolved here rather than at fill time because the order row now
            # carries it, and the fill path looks the position up through the
            # order — a venue-less order could not say which position to touch.
            # Paper simulates internally and reaches no exchange, but a paper
            # book that cannot say which venue it models stops matching the live
            # one, which is the only thing paper is for.
            venue = intent.get("venue") or venue_for_symbol(symbol, crypto_default=self._settings.default_venue)

            # 1. Create PaperOrder + enqueue OrderCreated in the SAME
            #    transaction. If the order row commits, the event is
            #    guaranteed to be delivered (by the dispatcher). If the
            #    commit fails, neither landed.
            order_created_events = self._build_order_created_events(
                order_id=order_id,
                intent_id=intent_id,
                symbol=symbol,
                side=order_side,
                order_type="market",
                quantity=quantity,
                price=reference_price if reference_price > 0 else None,
                strategy_id=strategy_id,
                created_at=now,
                upstream_trace_id=upstream_trace_id,
                upstream_event_id=upstream_event_id,
            )
            order = await self._store.create_pending_order(
                order_id=order_id,
                intent_id=intent_id,
                venue=venue,
                symbol=symbol,
                side=order_side,
                order_type="market",
                quantity=quantity,
                price=reference_price if reference_price > 0 else None,
                strategy_id=strategy_id,
                outbox_events=order_created_events,
            )
            # Non-durable fallback: publish what the in-memory store
            # could not atomically enqueue. Durable path leaves this to
            # the OutboxDispatcher.
            if not self._store.is_durable:
                await self._publish_events_directly(order_created_events)

            # 2. Simulate fill
            if reference_price <= 0:
                logger.warning(
                    "skipping_fill_no_reference_price",
                    order_id=order_id,
                    intent_id=intent_id,
                )
                return

            fill = self._fill_simulator.simulate_market_fill(
                side=order_side,
                quantity=quantity,
                reference_price=reference_price,
            )

            # Forward the upstream intent's triple-barrier state (if
            # any) onto the position.updated event so portfolio-state-
            # svc can persist it on position open. None for non-triple-
            # barrier strategies — same as today, no behaviour change.
            barrier_state = intent.get("barrier_state")
            # Phase 2 (order-management): forward trailing-stop config so
            # portfolio-state-svc can initialize trailing_stop_state on open.
            exit_method = intent.get("exit_method")
            trail_atr_mult = intent.get("trail_atr_mult")
            atr_at_entry = intent.get("atr_at_entry")
            trail_distance_bps = intent.get("trail_distance_bps")

            # 3. Flip order to FILLED, update position/balance, and
            #    enqueue OrderFilled + PositionUpdated + BalanceUpdated
            #    in ONE transaction. This closes the torn-write window
            #    that previously existed between "row flipped to FILLED"
            #    and "event published to NATS".
            def _events_for_fill(o: PaperOrder, p: PaperPosition, b: PaperBalance) -> Sequence[OutboxEvent]:
                filled_at = clock.now()
                return self._build_fill_events(
                    o,
                    fill,
                    p,
                    b,
                    filled_at,
                    venue,
                    upstream_trace_id=upstream_trace_id,
                    upstream_event_id=upstream_event_id,
                    barrier_state=barrier_state,
                    exit_method=exit_method,
                    trail_atr_mult=trail_atr_mult,
                    atr_at_entry=atr_at_entry,
                    trail_distance_bps=trail_distance_bps,
                )

            order, position, balance, fill_events = await self._store.apply_fill_to_order(
                order_id=order.order_id,
                fill=fill,
                build_events=_events_for_fill,
            )
            if not self._store.is_durable:
                await self._publish_events_directly(fill_events)

            logger.info(
                "intent_executed",
                intent_id=intent_id,
                order_id=order_id,
                symbol=symbol,
                fill_price=str(fill.fill_price),
                fee=str(fill.fee),
                slippage_bps=str(fill.slippage_bps),
                latency_ms=fill.latency_ms,
                outbox_events=len(order_created_events) + len(fill_events),
            )

        except Exception:
            logger.exception("intent_processing_failed", payload=str(payload)[:500])
            raise

    # ------------------------------------------------------------------
    # Event building (outbox rows)
    # ------------------------------------------------------------------

    def _build_order_created_events(
        self,
        *,
        order_id: str,
        intent_id: str,
        symbol: str,
        side: str,
        order_type: str,
        quantity: Decimal,
        price: Decimal | None,
        strategy_id: str,
        created_at,
        upstream_trace_id: str | None = None,
        upstream_event_id: str | None = None,
    ) -> Sequence[OutboxEvent]:
        """Build the single ``order.created`` event for the outbox.

        Called *before* the store insert so the event can ride inside
        the same transaction that persists the order row.
        """
        payload = OrderCreatedPayload(
            order_id=order_id,
            intent_id=intent_id,
            symbol=symbol,
            side=side,
            order_type=order_type,
            quantity=quantity,
            price=price,
            strategy_id=strategy_id,
            environment=TradingEnvironment.PAPER,
            created_at=created_at,
        )
        envelope = EventEnvelope.create(
            event_type="order.created",
            source="paper-execution-svc",
            environment=TradingEnvironment.PAPER,
            payload=payload.model_dump(),
            trace_id=upstream_trace_id,
            causation_id=upstream_event_id,
        )
        subject = Subjects.ORDER_CREATED.format(env="paper", symbol=symbol)
        return (
            OutboxEvent(
                subject=subject,
                event_type="order.created",
                envelope=envelope.model_dump(mode="json"),
                aggregate_id=order_id,
            ),
        )

    def _build_fill_events(
        self,
        order: PaperOrder,
        fill: SimulatedFill,
        position: PaperPosition,
        balance: PaperBalance,
        filled_at,
        venue: str,
        *,
        upstream_trace_id: str | None = None,
        upstream_event_id: str | None = None,
        barrier_state: dict[str, Any] | None = None,
        exit_method: str | None = None,
        trail_atr_mult: float | None = None,
        atr_at_entry: str | Decimal | None = None,
        trail_distance_bps: int | None = None,
    ) -> Sequence[OutboxEvent]:
        """Build the three post-fill events for the outbox.

        All three events share the same transaction as the fill itself,
        so consumers see them either all at once (after commit +
        dispatch) or not at all (on rollback).
        """
        return (
            self._build_order_filled_event(
                order,
                fill,
                filled_at,
                upstream_trace_id=upstream_trace_id,
                upstream_event_id=upstream_event_id,
            ),
            self._build_position_updated_event(
                position,
                filled_at,
                venue=venue,
                upstream_trace_id=upstream_trace_id,
                upstream_event_id=upstream_event_id,
                barrier_state=barrier_state,
                exit_method=exit_method,
                trail_atr_mult=trail_atr_mult,
                atr_at_entry=atr_at_entry,
                trail_distance_bps=trail_distance_bps,
            ),
            self._build_balance_updated_event(
                balance,
                filled_at,
                upstream_trace_id=upstream_trace_id,
                upstream_event_id=upstream_event_id,
            ),
        )

    @staticmethod
    def _build_order_filled_event(
        order: PaperOrder,
        fill: SimulatedFill,
        filled_at,
        *,
        upstream_trace_id: str | None = None,
        upstream_event_id: str | None = None,
    ) -> OutboxEvent:
        payload = OrderFilledPayload(
            order_id=order.order_id,
            intent_id=order.intent_id,
            symbol=order.symbol,
            side=order.side,
            filled_quantity=fill.quantity,
            remaining_quantity=Decimal("0"),
            fill_price=fill.fill_price,
            commission=fill.fee,
            commission_asset=fill.fee_currency,
            strategy_id=order.strategy_id,
            environment=TradingEnvironment.PAPER,
            filled_at=filled_at,
        )
        envelope = EventEnvelope.create(
            event_type="order.filled",
            source="paper-execution-svc",
            environment=TradingEnvironment.PAPER,
            payload=payload.model_dump(),
            trace_id=upstream_trace_id,
            causation_id=upstream_event_id,
        )
        subject = Subjects.ORDER_FILLED.format(env="paper", symbol=order.symbol)
        return OutboxEvent(
            subject=subject,
            event_type="order.filled",
            envelope=envelope.model_dump(mode="json"),
            aggregate_id=order.order_id,
        )

    @staticmethod
    def _build_position_updated_event(
        position: PaperPosition,
        updated_at,
        *,
        venue: str,
        upstream_trace_id: str | None = None,
        upstream_event_id: str | None = None,
        barrier_state: dict[str, Any] | None = None,
        exit_method: str | None = None,
        trail_atr_mult: float | None = None,
        atr_at_entry: str | Decimal | None = None,
        trail_distance_bps: int | None = None,
    ) -> OutboxEvent:
        atr_decimal: Decimal | None = None
        if atr_at_entry is not None:
            try:
                atr_decimal = Decimal(str(atr_at_entry))
            except (InvalidOperation, TypeError):
                atr_decimal = None
        payload = PositionUpdatedPayload(
            position_id=position.id,
            symbol=position.symbol,
            side=position.side,
            quantity=position.quantity,
            entry_price=position.avg_entry_price,
            current_price=position.current_price,
            unrealised_pnl=position.unrealized_pnl,
            realised_pnl=position.realized_pnl,
            strategy_id=position.strategy_id,
            environment=TradingEnvironment.PAPER,
            venue=venue,
            barrier_state=barrier_state,
            exit_method=exit_method,
            trail_atr_mult=float(trail_atr_mult) if trail_atr_mult is not None else None,
            atr_at_entry=atr_decimal,
            trail_distance_bps=int(trail_distance_bps) if trail_distance_bps is not None else None,
            updated_at=updated_at,
        )
        envelope = EventEnvelope.create(
            event_type="position.updated",
            source="paper-execution-svc",
            environment=TradingEnvironment.PAPER,
            payload=payload.model_dump(),
            trace_id=upstream_trace_id,
            causation_id=upstream_event_id,
        )
        subject = Subjects.POSITION_UPDATED.format(env="paper", symbol=position.symbol)
        return OutboxEvent(
            subject=subject,
            event_type="position.updated",
            envelope=envelope.model_dump(mode="json"),
            aggregate_id=str(position.id),
        )

    @staticmethod
    def _build_balance_updated_event(
        balance: PaperBalance,
        updated_at,
        *,
        upstream_trace_id: str | None = None,
        upstream_event_id: str | None = None,
    ) -> OutboxEvent:
        payload = BalanceUpdatedPayload(
            total_equity=balance.total_equity,
            available_balance=balance.available_balance,
            margin_used=balance.margin_used,
            unrealised_pnl=balance.unrealized_pnl,
            realised_pnl_today=balance.realized_pnl_today,
            environment=TradingEnvironment.PAPER,
            updated_at=updated_at,
        )
        envelope = EventEnvelope.create(
            event_type="balance.updated",
            source="paper-execution-svc",
            environment=TradingEnvironment.PAPER,
            payload=payload.model_dump(),
            trace_id=upstream_trace_id,
            causation_id=upstream_event_id,
        )
        subject = Subjects.BALANCE_UPDATED.format(env="paper")
        return OutboxEvent(
            subject=subject,
            event_type="balance.updated",
            envelope=envelope.model_dump(mode="json"),
            aggregate_id="paper",
        )

    # ------------------------------------------------------------------
    # Direct publish (non-durable fallback ONLY)
    # ------------------------------------------------------------------

    async def _publish_events_directly(self, events: Sequence[OutboxEvent]) -> None:
        """Publish *events* to NATS bypassing the outbox.

        This is intentionally reserved for the non-durable in-memory
        store path, which has no Postgres transaction to bind the event
        to. In that mode the service is already running with
        "fills-might-be-lost-on-crash" semantics; doing best-effort
        publishes here is no worse than the state of the art before the
        outbox was introduced.
        """
        if not events:
            return
        bus = get_nats()
        for event in events:
            await self._publish_with_retry(
                bus,
                event.subject,
                event.envelope,
                event_name=event.event_type,
            )

    async def _publish_with_retry(self, bus, subject: str, envelope: Any, *, event_name: str) -> None:
        """Publish with bounded retries (non-durable path only)."""

        async def _do() -> None:
            await bus.publish(subject, envelope)

        def _log_retry(attempt: int, err: BaseException) -> None:
            logger.warning(
                "publish_retry",
                event_name=event_name,
                subject=subject,
                attempt=attempt,
                error=str(err),
            )

        await retry_async(_do, policy=self._publish_retry_policy, on_retry=_log_retry)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _direction_to_side(direction: str) -> str:
        """Map intent direction to order side.

        long / close_short -> buy
        short / close_long -> sell
        """
        if direction in ("long", "close_short"):
            return OrderSide.BUY
        if direction in ("short", "close_long"):
            return OrderSide.SELL
        msg = f"Unknown direction: {direction}"
        raise ValueError(msg)
