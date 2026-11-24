"""Exposure accounting for the risk engine.

The risk gate checks ``open_position_count``, ``gross_exposure`` and
``net_exposure`` from ``trading.risk_state`` (see ``checks.py``). Those
columns must reflect reality during and after every fill — otherwise
``MAX_CONCURRENT_POSITIONS`` is unenforced and gross/net exposure caps
are decorative.

Why this module exists
----------------------

Prior to this fix, ``state.update_from_fill`` was defined but never
called. Live-execution-svc only published ``orders.{env}.filled.>`` and
``orders.{env}.terminal.>``; nothing in the risk engine subscribed to
either. The first supervised testnet run produced 35 fills with
``open_position_count`` stuck at 0 — the cap never bound.

Design
------

* Subscribe to ``orders.{env}.filled.>`` (durable consumer per env, so
  redeliveries on restart are at-least-once).
* Maintain an in-memory signed-quantity ledger keyed by ``(env, symbol)``.
  A long is a positive quantity; a short is negative. Buys add the fill
  qty; sells subtract.
* After each fill, recompute the three aggregates *for that env only*
  and call ``RiskStateManager.set_exposure``. The risk_state row is
  authoritative for the gate's read path.
* The in-memory ledger is rehydrated on startup from
  ``trading.paper_orders`` so a restart does not lose accounting. The
  durable consumer would also redeliver, but DB hydration is the
  fast-and-correct path: missed fills (e.g. consumer rotation) cannot
  silently corrupt the count.

Caveats
-------

* ``gross_exposure`` is computed using the **last fill price** as a
  mark, not a real-time mark. For supervised testnet correctness this
  is sufficient — caps are conservative and the lag is bounded by
  fill rate.
* Position closes (a sell that flips a long to flat) zero the symbol's
  contribution exactly when |signed_qty| <= ``_QUANTITY_EPSILON``. This
  avoids float-noise positions hanging around forever.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from platform_config import get_nats, get_session
from platform_events.envelope import EventEnvelope
from platform_events.payloads.orders import OrderFilledPayload
from platform_observability import get_logger
from risk_engine_svc.state import RiskStateManager

logger = get_logger(__name__)

#: Below this absolute signed quantity, a position is considered closed.
#: Set higher than typical fee/rounding noise but well below any
#: realistic position size.
_QUANTITY_EPSILON: Decimal = Decimal("0.00000001")


class ExposureTracker:
    """Subscribes to fills and keeps risk_state.{open_position_count,
    gross_exposure, net_exposure} in sync with the live order book.

    One instance covers any number of environments — pass them via
    ``start(environments=...)``. Each environment gets its own durable
    consumer named ``risk-engine-fills-{env}`` and its own slice of
    the in-memory ledger.
    """

    def __init__(self, state_manager: RiskStateManager) -> None:
        self._state = state_manager
        # (env, symbol) -> signed quantity. Positive = long, negative = short.
        self._positions: dict[tuple[str, str], Decimal] = {}
        # (env, symbol) -> last fill price. Used as a mark for gross/net.
        self._last_price: dict[tuple[str, str], Decimal] = {}
        self._started_envs: list[str] = []

    # ------------------------------------------------------------------
    # Pure logic — testable without NATS or DB
    # ------------------------------------------------------------------

    def apply_fill(
        self,
        environment: str,
        symbol: str,
        side: str,
        filled_quantity: Decimal,
        fill_price: Decimal,
    ) -> tuple[int, float, float]:
        """Apply a fill and return the new aggregates for *environment*.

        Args:
            environment: ``live`` / ``paper`` / etc.
            symbol: Exchange symbol, e.g. ``BTC-USDT``.
            side: ``buy`` or ``sell`` (case-insensitive).
            filled_quantity: Filled qty as a non-negative Decimal.
            fill_price: Fill price as a positive Decimal.

        Returns:
            ``(open_position_count, gross_exposure, net_exposure)`` for
            the environment after applying this fill. Aggregates are
            floats to match the ``risk_state`` column types.
        """
        if filled_quantity < 0:
            raise ValueError("filled_quantity must be non-negative")
        if fill_price < 0:
            raise ValueError("fill_price must be non-negative")

        side_normalized = side.strip().lower()
        if side_normalized == "buy":
            signed_delta = filled_quantity
        elif side_normalized == "sell":
            signed_delta = -filled_quantity
        else:
            raise ValueError(f"unknown side: {side!r}")

        key = (environment, symbol)
        prev_qty = self._positions.get(key, Decimal("0"))
        new_qty = prev_qty + signed_delta
        self._positions[key] = new_qty
        # Always record the latest mark, even if the position is now
        # flat — keeps accounting deterministic if the position is
        # reopened later.
        self._last_price[key] = fill_price

        return self._aggregates(environment)

    def _aggregates(self, environment: str) -> tuple[int, float, float]:
        """Compute (open_count, gross_exposure, net_exposure) for *environment*."""
        env_keys = [k for k in self._positions if k[0] == environment]

        open_count = 0
        gross = Decimal("0")
        net = Decimal("0")
        for k in env_keys:
            qty = self._positions[k]
            if abs(qty) <= _QUANTITY_EPSILON:
                continue
            mark = self._last_price.get(k, Decimal("0"))
            open_count += 1
            gross += abs(qty) * mark
            net += qty * mark
        return open_count, float(gross), float(net)

    def get_position(self, environment: str, symbol: str) -> Decimal:
        """Return the current signed quantity for ``(env, symbol)``."""
        return self._positions.get((environment, symbol), Decimal("0"))

    def reset(self) -> None:
        """Clear the in-memory ledger. Used for tests + re-hydration."""
        self._positions.clear()
        self._last_price.clear()

    # ------------------------------------------------------------------
    # NATS wiring
    # ------------------------------------------------------------------

    async def start(self, environments: Iterable[str]) -> None:
        """Subscribe to ``orders.{env}.filled.>`` for each environment.

        Idempotent — safe to call multiple times. Each environment is
        subscribed at most once; subsequent calls for the same env are
        no-ops.
        """
        bus = get_nats()
        for env in environments:
            if env in self._started_envs:
                continue

            # Hydrate the in-memory ledger from the orders table BEFORE
            # subscribing, so the first fill we process doesn't
            # double-count anything that was already on disk.
            await self._hydrate_from_db(env)

            subject = f"orders.{env}.filled.>"
            await bus.subscribe(
                subject,
                durable=f"risk-engine-fills-{env}",
                handler=self._handle_fill,
                stream="ORDERS",
            )
            self._started_envs.append(env)
            logger.info(
                "exposure_tracker_subscribed",
                environment=env,
                subject=subject,
            )

        # After hydration, push the recomputed exposure into the DB so
        # the gate's first read after restart sees the truth.
        for env in self._started_envs:
            count, gross, net = self._aggregates(env)
            await self._state.set_exposure(env, count, gross, net)
            logger.info(
                "exposure_hydrated",
                environment=env,
                open_position_count=count,
                gross_exposure=gross,
                net_exposure=net,
            )

    async def _handle_fill(self, raw: dict) -> None:
        """NATS handler for one ``orders.{env}.filled.{symbol}`` message.

        Receives the already-parsed envelope dict from
        ``platform_config.nats_client.NatsBus.subscribe`` (it decodes
        the bytes and json-loads them before invoking the handler), not
        a raw NATS Msg.
        """
        try:
            envelope = EventEnvelope.model_validate(raw)
            payload = OrderFilledPayload.model_validate(envelope.payload)
        except Exception as exc:  # noqa: BLE001 — log + drop; bad msg shouldn't block stream
            logger.warning(
                "exposure_tracker_bad_envelope",
                error=str(exc),
            )
            return

        try:
            count, gross, net = self.apply_fill(
                environment=payload.environment,
                symbol=payload.symbol,
                side=payload.side,
                filled_quantity=Decimal(str(payload.filled_quantity)),
                fill_price=Decimal(str(payload.fill_price)),
            )
        except ValueError as exc:
            logger.warning(
                "exposure_tracker_invalid_fill",
                environment=payload.environment,
                symbol=payload.symbol,
                error=str(exc),
            )
            return

        await self._state.set_exposure(
            payload.environment,
            count,
            gross,
            net,
        )
        logger.info(
            "exposure_updated",
            environment=payload.environment,
            symbol=payload.symbol,
            side=payload.side,
            filled_quantity=str(payload.filled_quantity),
            fill_price=str(payload.fill_price),
            new_open_count=count,
            new_gross_exposure=gross,
            new_net_exposure=net,
        )

    async def _hydrate_from_db(self, environment: str) -> None:
        """Replay all filled paper orders from ``trading.paper_orders``.

        We don't import the paper-execution-svc model (cross-service
        coupling) — raw SQL keeps the dependency surface minimal and
        the query is trivial. Only ``filled`` and ``partial`` rows
        contribute to exposure. Paper is the only execution environment
        the platform ships, so other environments start empty.
        """
        if environment != "paper":
            return
        from sqlalchemy import text

        async with get_session() as session:
            result = await session.execute(
                text(
                    """
                    SELECT symbol, side, filled_quantity, avg_fill_price
                    FROM trading.paper_orders
                    WHERE status IN ('filled', 'partial')
                      AND filled_quantity > 0
                      AND avg_fill_price IS NOT NULL
                    ORDER BY created_at ASC
                    """
                ),
            )
            rows = result.fetchall()

        replayed = 0
        for row in rows:
            try:
                self.apply_fill(
                    environment=environment,
                    symbol=row.symbol,
                    side=row.side,
                    filled_quantity=Decimal(str(row.filled_quantity)),
                    fill_price=Decimal(str(row.avg_fill_price)),
                )
                replayed += 1
            except ValueError:
                continue
        logger.info(
            "exposure_tracker_hydrated",
            environment=environment,
            rows=replayed,
        )
