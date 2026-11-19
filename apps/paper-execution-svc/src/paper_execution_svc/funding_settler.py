"""Periodic funding-payment settler for paper-trading perp positions.

Why this module exists: ``paper-execution-svc`` simulates fills + price
moves but did NOT model the 8-hourly funding payments that perpetual
futures positions pay/receive. For ``funding_arb`` strategies — whose
*entire* edge is collecting funding income — paper trading produced
realized PnL that reflected only fees and slippage, never the strategy
signal itself. We documented this gap on day-2 (2026-05-02) when BTC
funding-arb's realized PnL after 24h matched fees almost exactly.

Design: a single asyncio task per service lifecycle runs every
``poll_interval_s`` (default 60s, well below the 8h funding cadence).
On each tick:

1. Find every open paper position (``side != 'flat'``).
2. For each, find unsettled ``market_data.funding_rates`` rows whose
   ``funding_time`` is at or after ``position.opened_at``.
3. For each such (position, funding_event) pair, compute the settlement
   amount and write it as one immutable row in
   ``trading.paper_funding_settlements``, then update the position's
   ``realized_pnl`` and the global paper balance's ``realized_pnl_today``
   / ``total_equity`` / ``available_balance`` — all in one transaction.

Sign convention (Binance perp): when funding rate > 0, longs pay
shorts; when < 0, shorts pay longs. Settlement amount sign:

    side_sign = -1 if side == 'long' else +1
    settlement = side_sign * quantity * funding_rate * mark_price

Idempotency: the UNIQUE constraint on
``(funding_event_id, strategy_id, symbol)`` makes re-runs no-ops. The
settler can crash, restart, or run with overlapping windows without
double-crediting any position.

Mark price preference: prefer ``funding_rates.mark_price`` (mainnet
fapi snapshot at funding_time). Fall back to ``position.current_price``
when mark is NULL — a small approximation, but funding events with
NULL mark are rare and the alternative is skipping them entirely.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import text

from platform_config import get_clock, get_session
from platform_observability import get_logger

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)


# Look-back window for unsettled funding events. With 60s poll cadence
# any reasonable lag still falls inside this window; we don't need to
# scan all of history. 7 days bounds the per-tick work and is
# comfortably above the 8h funding cadence even if the settler is down
# for a multi-day weekend.
_LOOKBACK_DAYS = 7


# This is the meat of the settler — a single CTE-driven SQL statement
# that selects every (position, funding_event) pair that needs settling
# and INSERTs a row per pair. ON CONFLICT is the idempotency mechanism;
# the UNIQUE constraint on (funding_event_id, strategy_id, symbol) makes
# re-runs no-ops.
#
# Why a single SQL instead of a per-pair Python loop:
# - One round-trip vs. N. Settler ticks become near-instant.
# - The DB sees the whole batch atomically; partial-write on crash is
#   impossible (the txn either commits the lot or none).
# - RETURNING gives us back exactly what got inserted so the Python
#   side knows what to log + what amounts to apply to position +
#   balance rows below.
_SETTLE_PAIRS_SQL = text(
    """
    WITH unsettled AS (
        SELECT
            fr.id              AS funding_event_id,
            fr.symbol          AS symbol,
            fr.funding_time    AS funding_time,
            fr.funding_rate    AS funding_rate,
            COALESCE(fr.mark_price, p.current_price) AS mark_price,
            p.strategy_id      AS strategy_id,
            p.side             AS side,
            p.quantity         AS quantity,
            -- side_sign: -1 for long (longs pay when rate > 0),
            -- +1 for short. Multiply by quantity (always positive),
            -- the rate, and the mark to get the cash flow into the
            -- position.
            CASE WHEN p.side = 'long' THEN -1 ELSE 1 END
                * p.quantity * fr.funding_rate
                * COALESCE(fr.mark_price, p.current_price)
                AS settlement_amount
        FROM market_data.funding_rates fr
        JOIN trading.paper_positions p ON p.symbol = fr.symbol
        WHERE p.side IN ('long', 'short')
          AND p.quantity > 0
          AND fr.funding_time > NOW() - (:lookback_days || ' days')::interval
          AND fr.funding_time >= COALESCE(p.opened_at, fr.funding_time)
          -- Must have a usable mark price (fr.mark_price OR fallback)
          AND COALESCE(fr.mark_price, p.current_price) > 0
          AND NOT EXISTS (
              SELECT 1 FROM trading.paper_funding_settlements s
              WHERE s.funding_event_id = fr.id
                AND s.strategy_id = p.strategy_id
                AND s.symbol = p.symbol
          )
    )
    INSERT INTO trading.paper_funding_settlements
        (funding_event_id, strategy_id, symbol, side, quantity,
         funding_rate, mark_price, settlement_amount)
    SELECT funding_event_id, strategy_id, symbol, side, quantity,
           funding_rate, mark_price, settlement_amount
    FROM unsettled
    ON CONFLICT (funding_event_id, strategy_id, symbol) DO NOTHING
    RETURNING id, strategy_id, symbol, settlement_amount, funding_event_id
    """
)


# Apply the settlement deltas to the per-position realized_pnl. Done as
# a single grouped UPDATE so we don't issue one statement per row.
# Position is matched by (symbol, strategy_id) — the natural key.
_APPLY_TO_POSITIONS_SQL = text(
    """
    UPDATE trading.paper_positions p
    SET realized_pnl = p.realized_pnl + d.delta,
        updated_at   = NOW()
    FROM (
        SELECT strategy_id, symbol, SUM(settlement_amount) AS delta
        FROM trading.paper_funding_settlements
        WHERE id = ANY(:settlement_ids)
        GROUP BY strategy_id, symbol
    ) d
    WHERE p.symbol = d.symbol
      AND p.strategy_id = d.strategy_id
    """
)


# Apply the total settlement delta to the single paper-balance row.
# Funding payments don't change margin_used (collateral) or
# unrealized_pnl (those are recomputed from positions). They DO move:
# - realized_pnl_today (the 24h running PnL)
# - total_equity (cash balance + unrealized)
# - available_balance (free cash for new positions)
_APPLY_TO_BALANCE_SQL = text(
    """
    UPDATE trading.paper_balances
    SET realized_pnl_today = realized_pnl_today + :delta,
        total_equity       = total_equity + :delta,
        available_balance  = available_balance + :delta,
        updated_at         = NOW()
    WHERE environment = 'paper'
    """
)


class FundingSettler:
    """Background task that credits funding payments to paper positions.

    One instance per service lifecycle. The poll loop is cheap — most
    ticks find zero unsettled events because funding cadence is 8h.
    """

    def __init__(self, *, poll_interval_s: float = 60.0) -> None:
        self._poll_interval_s = poll_interval_s
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        """Launch the polling loop."""
        if self._running:
            logger.warning("funding_settler_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="paper-funding-settler")
        logger.info(
            "funding_settler_started",
            poll_interval_s=self._poll_interval_s,
        )

    async def stop(self) -> None:
        """Cancel the polling loop."""
        if not self._running:
            return
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 — shutdown swallow
                pass
            self._task = None
        logger.info("funding_settler_stopped")

    async def _loop(self) -> None:
        clock = get_clock()
        try:
            # Run one cycle immediately so the first settlement happens
            # at startup (catches any events that landed while we were
            # down) and not after a full poll_interval_s.
            while self._running:
                try:
                    await self.settle_once()
                except Exception:
                    logger.exception("funding_settler_tick_error")
                await clock.sleep(self._poll_interval_s)
        except asyncio.CancelledError:
            logger.debug("funding_settler_cancelled")
        except Exception:
            logger.exception("funding_settler_loop_error")

    async def settle_once(self) -> int:
        """Find every unsettled (position, funding_event) pair and credit
        the resulting cash flow. Returns the number of settlements written.

        All three writes (settlement INSERT, position UPDATE, balance
        UPDATE) commit together. A crash mid-flight rolls back the
        whole tick; the next tick re-discovers the same unsettled
        pairs and tries again.
        """
        async with get_session() as session:
            inserted_rows = await self._insert_settlements(session)
            if not inserted_rows:
                # No new settlements — fast path, just return without
                # the position/balance UPDATEs (they'd be no-ops anyway).
                return 0

            settlement_ids = [r.id for r in inserted_rows]
            total_delta = sum(
                (Decimal(str(r.settlement_amount)) for r in inserted_rows),
                Decimal("0"),
            )

            # Apply per-position delta (grouped by (strategy_id, symbol)
            # in case a single tick settles multiple events for the
            # same position).
            await session.execute(
                _APPLY_TO_POSITIONS_SQL,
                {"settlement_ids": settlement_ids},
            )

            # Apply total delta to the paper balance row.
            await session.execute(
                _APPLY_TO_BALANCE_SQL,
                {"delta": total_delta},
            )

            await session.commit()

            for r in inserted_rows:
                logger.info(
                    "funding_settled",
                    strategy_id=r.strategy_id,
                    symbol=r.symbol,
                    settlement_amount=str(r.settlement_amount),
                    funding_event_id=str(r.funding_event_id),
                )
            logger.info(
                "funding_settler_tick_complete",
                settlements=len(inserted_rows),
                total_delta=str(total_delta),
            )
            return len(inserted_rows)

    async def _insert_settlements(self, session: AsyncSession) -> list:
        """Run the INSERT…RETURNING; return the list of newly-inserted rows.

        Each row carries: ``id`` (PK), ``strategy_id``, ``symbol``,
        ``settlement_amount``, ``funding_event_id``. The caller uses
        ``id`` to apply the position UPDATE and ``settlement_amount``
        for the balance delta + audit logs.
        """
        result = await session.execute(
            _SETTLE_PAIRS_SQL,
            {"lookback_days": str(_LOOKBACK_DAYS)},
        )
        return list(result)
