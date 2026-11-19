"""DB readers for the watchdog (real Postgres)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

from portfolio_state_svc.watchdog.models import OpenPositionView

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession


async def open_positions(db: AsyncSession) -> Sequence[OpenPositionView]:
    """Read all non-flat, non-zero-quantity positions from portfolio.positions."""
    rows = await db.execute(
        text(
            """
            SELECT environment, venue, symbol, strategy_id, side,
                   quantity, avg_entry_price, current_price,
                   unrealized_pnl, opened_at, updated_at,
                   barrier_state, trailing_stop_state
            FROM portfolio.positions
            WHERE side != 'flat' AND quantity > 0
            ORDER BY environment, venue, symbol, strategy_id
            """
        )
    )
    return [
        OpenPositionView(
            environment=r.environment,
            venue=r.venue,
            symbol=r.symbol,
            strategy_id=r.strategy_id,
            side=r.side,
            quantity=float(r.quantity),
            avg_entry_price=float(r.avg_entry_price),
            current_price=float(r.current_price),
            unrealized_pnl=float(r.unrealized_pnl),
            opened_at=r.opened_at,
            updated_at=r.updated_at,
            # asyncpg returns JSONB as a Python dict directly. Older
            # rows opened before migration 0016 have NULL → None.
            barrier_state=r.barrier_state,
            trailing_stop_state=r.trailing_stop_state,
        )
        for r in rows
    ]


async def update_position_trailing_state(
    db: AsyncSession,
    *,
    environment: str,
    venue: str,
    symbol: str,
    strategy_id: str,
    trailing_stop_state: dict[str, Any],
) -> None:
    """Persist an updated trailing_stop_state for one position row.

    Uses the (environment, venue, symbol, strategy_id) composite key — matches
    the unique constraint ``uq_portfolio_pos`` as amended in V3. Without the
    venue the UPDATE would touch every venue's row for the symbol, writing one
    venue's high-water mark onto another's trailing stop. Caller is responsible
    for committing the session (we don't commit here so multiple HWM updates in
    one tick coalesce into a single transaction).
    """
    await db.execute(
        text(
            """
            UPDATE portfolio.positions
            SET trailing_stop_state = :state,
                updated_at = NOW()
            WHERE environment = :env
              AND venue = :venue
              AND symbol = :sym
              AND strategy_id = :sid
              AND side != 'flat'
              AND quantity > 0
            """
        ),
        {
            "state": json.dumps(trailing_stop_state),
            "env": environment,
            "venue": venue,
            "sym": symbol,
            "sid": strategy_id,
        },
    )


async def degraded_strategies(
    db: AsyncSession,
    *,
    lookback_hours: int,
) -> dict[str, tuple[datetime, str | None]]:
    """Return strategies with at least one recent is_degraded=true row.

    Uses the MOST RECENT row per strategy within lookback (DISTINCT ON).
    """
    rows = await db.execute(
        text(
            """
            SELECT DISTINCT ON (strategy_id)
                   strategy_id, evaluated_at, degradation_reason
            FROM evaluation.evaluation_reports
            WHERE is_degraded = true
              AND evaluated_at > NOW() - (:lookback || ' hours')::interval
            ORDER BY strategy_id, evaluated_at DESC
            """
        ),
        {"lookback": str(lookback_hours)},
    )
    out: dict[str, tuple[datetime, str | None]] = {}
    for r in rows:
        out[r.strategy_id] = (r.evaluated_at, r.degradation_reason)
    return out


async def cumulative_realized_pnl_by_strategy(
    db: AsyncSession,
) -> dict[str, float]:
    """Return cumulative realized PnL per ``strategy_id`` summed across all
    positions (open + flat) for that strategy.

    Used by Rule D (``cumulative_loss``). For windowed semantics, this
    is paired with :func:`watchdog_pnl_anchors_by_strategy` — Rule D
    fires on ``cumulative - anchor`` (loss accrued since activation),
    not on raw ``cumulative``.

    Note: ``realized_pnl`` on a position row is cumulative since the
    row's lifetime. The anchor (set on activation by
    ``scripts/activate_strategy.py``) lets Rule D ignore pre-activation
    loss without losing the audit trail in the position rows.
    """
    rows = await db.execute(
        text(
            """
            SELECT strategy_id, SUM(realized_pnl) AS total_realized
            FROM portfolio.positions
            GROUP BY strategy_id
            """
        )
    )
    return {r.strategy_id: float(r.total_realized) for r in rows}


async def watchdog_pnl_anchors_by_strategy(
    db: AsyncSession,
) -> dict[str, float]:
    """Return the watchdog Rule D PnL anchor per ``strategy_id``.

    The anchor is the cumulative realized PnL at the time the strategy
    was last activated (set by ``scripts/activate_strategy.py``).
    Rule D's windowed semantics are:

        windowed_loss = cumulative_realized_pnl - anchor
        fire if windowed_loss <= -threshold

    A strategy that has never been (re)activated by the new tool has
    anchor=0, which makes the windowed semantics equal to the legacy
    all-time semantics — back-compat for pre-PR-#46 strategies.
    """
    rows = await db.execute(
        text(
            """
            SELECT strategy_id, watchdog_pnl_anchor
            FROM strategies.strategies
            """
        )
    )
    return {r.strategy_id: float(r.watchdog_pnl_anchor) for r in rows}


async def live_position_drift_count(db: AsyncSession) -> int:
    """Count (symbol, strategy_id) pairs where ``portfolio.positions`` live
    rows disagree with the position live-execution-svc would derive.

    Symmetric to :func:`paper_position_drift_count`, but the live source of
    truth is the ORDERS ledger rather than a per-position table, so this has to
    re-derive the position the same way live-execution-svc does.

    That derivation is ANCHORED. A row in ``portfolio.position_checkpoints`` is
    exchange-verified truth as of its ``as_of`` — written either by a reconcile
    or, for ``source='periodic'``, by ``refresh_checkpoints`` once
    reconciliation-svc has confirmed the symbol carries no position_drift. From
    an anchor we replay ONLY fills submitted after it, exactly as
    ``_publish_position_updated_after_fill`` does. Without a checkpoint we fall
    back to full history, which is also what live-exec does.

    The anchor is what this reader was missing (fixed 2026-08-22). Replaying
    all-time orders re-derives positions from fills that predate exchange-side
    events the ledger never saw — testnet resets, liquidations, manual closes —
    which is the same failure that produced the 27-day book halt (RCA
    2026-06-30) before live-exec was anchored. The result here was permanent
    phantom drift: every tick reported live_drift_rows > 0 and dropped ALL live
    positions, so no live stop-loss or trailing stop could ever be enforced. On
    the book at the time of the fix it reported 2 drifting pairs; anchored, the
    same book reports 0.

    Drift > 0 still means what it always meant: the NATS mirroring from
    live-execution-svc into portfolio-state-svc is broken (subscription gap,
    NATS outage, handler bug), and the watchdog must not act on live rows while
    it is non-zero. See docs/runbooks/2026-05-08-paper-portfolio-drift-and-fix.md
    for the paper analog that surfaced the incident class.

    A row counts as drift when BOTH:
    * ``portfolio.positions`` has an OPEN row for the pair (side != flat AND
      quantity > 0). Without this gate, historical orphaned orders (deactivated
      strategies whose portfolio rows were cleaned up but whose order history
      still aggregates to non-zero) would pollute the count without
      representing an actionable risk — the watchdog only acts on rows that
      exist in ``portfolio.positions``.
    * AND the derived side or absolute quantity disagrees. A pair with no
      checkpoint and no fills derives flat, which disagrees with any open row.

    Keyed by (symbol, strategy_id) rather than by venue, to match the key
    live-execution-svc's own replay uses. ``live_execution.orders.venue`` is
    still NULL on the overwhelming majority of historical rows, so grouping by
    it would split every pre-V2 pair and manufacture drift.
    """
    rows = await db.execute(
        text(
            """
            WITH p AS (
                SELECT symbol, strategy_id, side,
                       quantity AS abs_qty
                FROM portfolio.positions
                WHERE environment = 'live'
                  AND side != 'flat'
                  AND quantity > 0
            ),
            ck AS (
                -- Newest checkpoint per pair. Checkpoints are keyed per venue;
                -- live-exec looks them up by (env, symbol, strategy_id) only,
                -- so collapse to the most recent to mirror that lookup.
                SELECT DISTINCT ON (symbol, strategy_id)
                       symbol, strategy_id, as_of,
                       CASE WHEN side = 'long' THEN quantity
                            WHEN side = 'short' THEN -quantity
                            ELSE 0 END AS anchor_signed_qty
                FROM portfolio.position_checkpoints
                WHERE environment = 'live'
                ORDER BY symbol, strategy_id, as_of DESC
            ),
            fills AS (
                -- Net signed quantity from filled orders AFTER the anchor.
                -- No anchor → full history (live-exec's back-compat path).
                SELECT o.symbol, o.strategy_id,
                       SUM(CASE WHEN o.side = 'buy' THEN o.filled_quantity
                                WHEN o.side = 'sell' THEN -o.filled_quantity
                                ELSE 0 END) AS fills_signed_qty
                FROM live_execution.orders o
                LEFT JOIN ck
                       ON ck.symbol = o.symbol
                      AND ck.strategy_id = o.strategy_id
                WHERE o.environment = 'live'
                  AND o.status = 'filled'
                  AND (ck.as_of IS NULL OR o.submitted_at > ck.as_of)
                GROUP BY o.symbol, o.strategy_id
            ),
            derived AS (
                -- LEFT JOIN from p, NOT FULL OUTER. Pairs that exist only in
                -- orders (deactivated strategies' historical orphans) are
                -- benign for the watchdog and don't count as drift.
                SELECT p.symbol, p.strategy_id, p.side, p.abs_qty,
                       COALESCE(ck.anchor_signed_qty, 0)
                         + COALESCE(fills.fills_signed_qty, 0) AS net_signed_qty
                FROM p
                LEFT JOIN ck USING (symbol, strategy_id)
                LEFT JOIN fills USING (symbol, strategy_id)
            )
            SELECT COUNT(*) AS drift_rows
            FROM derived
            WHERE side IS DISTINCT FROM (CASE WHEN net_signed_qty > 0 THEN 'long'
                                              WHEN net_signed_qty < 0 THEN 'short'
                                              ELSE 'flat' END)
               OR abs_qty IS DISTINCT FROM ABS(net_signed_qty)
            """
        )
    )
    return int(rows.scalar() or 0)


async def paper_position_drift_count(db: AsyncSession) -> int:
    """Count (symbol, strategy_id) pairs where ``portfolio.positions`` paper
    rows disagree with paper-execution-svc's authoritative
    ``trading.paper_positions`` ledger.

    Drift > 0 means the NATS-based mirroring from paper-execution-svc into
    portfolio-state-svc is lagging or broken: the watchdog sees a state
    that does NOT match the actual paper-exec ledger. Acting on that
    state can cause real damage — see
    docs/runbooks/2026-05-08-paper-portfolio-drift-and-fix.md for the
    incident this guard prevents.

    Returns the number of mismatched (symbol, strategy_id) pairs.

    A row counts as drift when ANY of the following hold:
    * portfolio side != trading side
    * portfolio quantity != trading quantity
    * the pair exists in one table but not the other (ignoring rows that
      are flat-and-zero in BOTH tables, which is the canonical "no
      position" representation)
    """
    rows = await db.execute(
        text(
            """
            WITH p AS (
                SELECT symbol, strategy_id, side, quantity
                FROM portfolio.positions
                WHERE environment = 'paper'
                  AND (side != 'flat' OR quantity > 0)
            ),
            t AS (
                SELECT symbol, strategy_id, side, quantity
                FROM trading.paper_positions
                WHERE side != 'flat' OR quantity > 0
            )
            SELECT COUNT(*) AS drift_rows
            FROM p
            FULL OUTER JOIN t USING (symbol, strategy_id)
            WHERE p.symbol IS NULL
               OR t.symbol IS NULL
               OR p.side IS DISTINCT FROM t.side
               OR p.quantity IS DISTINCT FROM t.quantity
            """
        )
    )
    return int(rows.scalar() or 0)
