"""Watchdog detector — pure violation-detection logic.

Six rules:
* stale_position — position open longer than ``max_position_age_hours``
* drawdown_breach — unrealized loss / notional > ``max_drawdown_pct``
* degraded_strategy — most-recent evaluation flagged ``is_degraded``
* cumulative_loss — windowed Rule D (loss since activation anchor)
* barrier_breach — triple-barrier exit hit (SL, TP, or time barrier)
* trailing_stop_breach — trailing stop trail crossed by current price

A single position can emit multiple violations per tick.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime as dt_class
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from portfolio_state_svc.watchdog.models import Violation

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from portfolio_state_svc.watchdog.models import OpenPositionView


@dataclass(frozen=True)
class DetectorSettings:
    """Subset of PortfolioStateSettings the detector needs (kept narrow for tests)."""

    max_position_age_hours: int
    max_drawdown_pct: float
    # Rule D — cumulative_loss. 0 disables the rule.
    max_cumulative_loss_usd: float = 0.0
    # Rule E — barrier_breach. ON by default for paper safety; testing
    # / debug can disable. NB: this gates DETECTION; the actual close
    # is gated by ``watchdog_auto_close_enabled`` at the closer layer.
    barrier_enforcement_enabled: bool = True
    # Rule F — trailing_stop_breach. ON by default. Same gating philosophy
    # as Rule E (barrier_breach): detection gate here; actual close gated
    # by ``watchdog_auto_close_enabled`` at the closer layer.
    trailing_stop_enforcement_enabled: bool = True


def _evaluate_barrier(
    *,
    barrier_state: dict[str, Any],
    side: str,
    current_price: float,
    now: datetime,
) -> str | None:
    """Return a one-line breach reason string, or None if barriers hold.

    Order of checks: TIME barrier → STOP-LOSS → TAKE-PROFIT. Time first
    so a position that's both stale AND in profit closes via time-exit
    rather than waiting for SL/TP to swing back through.

    All comparisons use ``Decimal`` to avoid float precision drift on
    the SL/TP boundary — a 0.5%-tight SL would otherwise have a few-bps
    sliver of false-negatives at every bar.
    """
    # Time barrier
    opened_iso = barrier_state.get("opened_at_iso")
    max_bars = barrier_state.get("max_holding_bars")
    bar_seconds = barrier_state.get("bar_interval_seconds")
    if opened_iso and max_bars and bar_seconds:
        try:
            opened_at = dt_class.fromisoformat(str(opened_iso))
            elapsed_bars = (now - opened_at).total_seconds() / float(bar_seconds)
            if elapsed_bars >= float(max_bars):
                return f"time_barrier elapsed_bars={elapsed_bars:.2f} >= max={max_bars}"
        except (ValueError, TypeError):
            # Bad timestamp → don't fire on it; let stale_position rule cover.
            pass

    # Stop-loss
    sl_raw = barrier_state.get("stop_loss")
    if sl_raw is not None:
        try:
            sl = Decimal(str(sl_raw))
            cur = Decimal(str(current_price))
            if (side == "long" and cur <= sl) or (side == "short" and cur >= sl):
                return f"stop_loss hit at {cur} vs SL={sl} ({side})"
        except (InvalidOperation, TypeError):
            pass

    # Take-profit
    tp_raw = barrier_state.get("take_profit")
    if tp_raw is not None:
        try:
            tp = Decimal(str(tp_raw))
            cur = Decimal(str(current_price))
            if (side == "long" and cur >= tp) or (side == "short" and cur <= tp):
                return f"take_profit hit at {cur} vs TP={tp} ({side})"
        except (InvalidOperation, TypeError):
            pass

    return None


def _evaluate_trailing_stop(
    *,
    trailing_stop_state: dict[str, Any] | None,
    side: str,
    current_price: Decimal,
) -> str | None:
    """Rule F: detect trailing-stop breach.

    Returns a breach reason string, or ``None`` if the trail holds (or if the
    position has no trailing_stop_state — legacy / opted-out positions).
    """
    if trailing_stop_state is None:
        return None
    trail_price_str = trailing_stop_state.get("current_trail_price")
    if trail_price_str is None:
        return None
    try:
        trail_price = Decimal(str(trail_price_str))
    except (InvalidOperation, TypeError):
        return None
    from portfolio_state_svc.watchdog.trailing import is_trail_breached  # noqa: PLC0415

    if is_trail_breached(side=side, current_price=current_price, trail_price=trail_price):
        hwm = trailing_stop_state.get("high_water_mark", "?")
        return f"trailing_stop_breach side={side} current={current_price} trail={trail_price} hwm={hwm}"
    return None


def detect_violations(
    *,
    positions: Sequence[OpenPositionView],
    degraded: dict[str, tuple[datetime, str | None]],
    settings: DetectorSettings,
    now: datetime,
    cumulative_realized_pnl: dict[str, float] | None = None,
    watchdog_pnl_anchors: dict[str, float] | None = None,
) -> list[Violation]:
    """Apply rules A, B, C, D to each non-flat position; return all violations.

    ``cumulative_realized_pnl`` maps strategy_id -> total realized PnL
    summed across all positions (open + flat) for that strategy. Used
    only by Rule D; pass an empty dict / ``None`` to skip the rule.

    ``watchdog_pnl_anchors`` maps strategy_id -> the PnL value at the
    last activation. Rule D fires on
    ``(cumulative - anchor) <= -threshold`` so reactivation gives a
    clean slate. A missing entry defaults to anchor=0 — equivalent to
    the legacy all-time semantics, preserving back-compat for
    strategies that haven't been (re)activated by the windowed tool.
    """
    if cumulative_realized_pnl is None:
        cumulative_realized_pnl = {}
    if watchdog_pnl_anchors is None:
        watchdog_pnl_anchors = {}
    out: list[Violation] = []
    for p in positions:
        if p.side == "flat" or p.quantity <= 0:
            continue

        # Rule A — stale position
        if p.opened_at is not None:
            age_hours = (now - p.opened_at).total_seconds() / 3600.0
            if age_hours > settings.max_position_age_hours:
                out.append(
                    Violation(
                        environment=p.environment,
                        venue=p.venue,
                        symbol=p.symbol,
                        strategy_id=p.strategy_id,
                        violation_kind="stale_position",
                        detected_at=now,
                        quantity=p.quantity,
                        avg_entry_price=p.avg_entry_price,
                        current_unrealized_pnl=p.unrealized_pnl,
                        detail={"position_age_hours": age_hours},
                    )
                )

        # Rule B — drawdown breach
        notional = p.quantity * p.avg_entry_price
        if notional > 0 and p.unrealized_pnl < 0:
            drawdown_pct = (abs(p.unrealized_pnl) / notional) * 100.0
            if drawdown_pct >= settings.max_drawdown_pct:
                out.append(
                    Violation(
                        environment=p.environment,
                        venue=p.venue,
                        symbol=p.symbol,
                        strategy_id=p.strategy_id,
                        violation_kind="drawdown_breach",
                        detected_at=now,
                        quantity=p.quantity,
                        avg_entry_price=p.avg_entry_price,
                        current_unrealized_pnl=p.unrealized_pnl,
                        detail={
                            "drawdown_pct": drawdown_pct,
                            "notional": notional,
                        },
                    )
                )

        # Rule C — degraded strategy
        if p.strategy_id in degraded:
            since, reason = degraded[p.strategy_id]
            out.append(
                Violation(
                    environment=p.environment,
                    venue=p.venue,
                    symbol=p.symbol,
                    strategy_id=p.strategy_id,
                    violation_kind="degraded_strategy",
                    detected_at=now,
                    quantity=p.quantity,
                    avg_entry_price=p.avg_entry_price,
                    current_unrealized_pnl=p.unrealized_pnl,
                    detail={
                        "degraded_since": since.isoformat(),
                        "degradation_reason": reason,
                    },
                )
            )

        # Rule D — cumulative_loss (windowed since last activation)
        # Catches strategies that bleed via many small round-trips
        # (each below the per-position drawdown threshold). Surfaced
        # 2026-05-02 by mean-rev-eth-v1 (-$7,651 cumulative across
        # 437 orders in 7 days; no other rule fired).
        #
        # Windowing fix (PR #46, 2026-05-06): the rule now fires on
        # loss accrued SINCE activation (cumulative - anchor), not
        # all-time cumulative. This prevents the close-reopen loop
        # antipattern bit ``tsmom-bnb-v1`` (legacy -$1,866 →
        # 3 watchdog closes/24h on a strategy that, freshly
        # reactivated, had no chance to actually breach the threshold).
        if settings.max_cumulative_loss_usd > 0:
            cumulative = cumulative_realized_pnl.get(p.strategy_id, 0.0)
            anchor = watchdog_pnl_anchors.get(p.strategy_id, 0.0)
            windowed_loss = cumulative - anchor
            if windowed_loss <= -settings.max_cumulative_loss_usd:
                out.append(
                    Violation(
                        environment=p.environment,
                        venue=p.venue,
                        symbol=p.symbol,
                        strategy_id=p.strategy_id,
                        violation_kind="cumulative_loss",
                        detected_at=now,
                        quantity=p.quantity,
                        avg_entry_price=p.avg_entry_price,
                        current_unrealized_pnl=p.unrealized_pnl,
                        detail={
                            "cumulative_realized_pnl": cumulative,
                            "watchdog_pnl_anchor": anchor,
                            "windowed_loss": windowed_loss,
                            "threshold_usd": -settings.max_cumulative_loss_usd,
                        },
                    )
                )

        # Rule E — barrier_breach (Phase B Day 4)
        # For positions opened by strategies parameterised with
        # ``exit_method='triple_barrier'`` (currently breakout-sol-v2 +
        # momentum-btc-v2), check whether SL hit, TP hit, or the time
        # barrier (max_holding_bars × bar_interval_seconds) has elapsed.
        #
        # Skip:
        # * NULL barrier_state (most strategies — funding_arb, mean_rev,
        #   tsmom, etc. — and all positions opened before migration 0016)
        # * barrier_enforcement_enabled=False (operator-disable for debug)
        #
        # When fires: closer.py's existing auto-close path issues the
        # close intent. The position opened with these explicit barriers
        # — respecting them is correct behaviour, not defensive override.
        if settings.barrier_enforcement_enabled and p.barrier_state is not None:
            breach_reason = _evaluate_barrier(
                barrier_state=p.barrier_state,
                side=p.side,
                current_price=p.current_price,
                now=now,
            )
            if breach_reason:
                out.append(
                    Violation(
                        environment=p.environment,
                        venue=p.venue,
                        symbol=p.symbol,
                        strategy_id=p.strategy_id,
                        violation_kind="barrier_breach",
                        detected_at=now,
                        quantity=p.quantity,
                        avg_entry_price=p.avg_entry_price,
                        current_unrealized_pnl=p.unrealized_pnl,
                        detail={
                            "reason": breach_reason,
                            "stop_loss": p.barrier_state.get("stop_loss"),
                            "take_profit": p.barrier_state.get("take_profit"),
                            "max_holding_bars": p.barrier_state.get("max_holding_bars"),
                            "bar_interval_seconds": p.barrier_state.get("bar_interval_seconds"),
                            "current_price": p.current_price,
                        },
                    )
                )

        # Rule F — trailing_stop_breach (Phase 2 of order-management architecture)
        # Reads ``trailing_stop_state`` populated at position open by service.py
        # (Task 2.4). NULL means the position opted out of trailing — skip.
        if settings.trailing_stop_enforcement_enabled and p.trailing_stop_state is not None:
            trail_reason = _evaluate_trailing_stop(
                trailing_stop_state=p.trailing_stop_state,
                side=p.side,
                current_price=Decimal(str(p.current_price)),
            )
            if trail_reason:
                out.append(
                    Violation(
                        environment=p.environment,
                        venue=p.venue,
                        symbol=p.symbol,
                        strategy_id=p.strategy_id,
                        violation_kind="trailing_stop_breach",
                        detected_at=now,
                        quantity=p.quantity,
                        avg_entry_price=p.avg_entry_price,
                        current_unrealized_pnl=p.unrealized_pnl,
                        detail={
                            "reason": trail_reason,
                            "high_water_mark": p.trailing_stop_state.get("high_water_mark"),
                            "current_trail_price": p.trailing_stop_state.get("current_trail_price"),
                            "current_price": p.current_price,
                        },
                    )
                )
                try:
                    from platform_observability.metrics import trailing_stop_breaches_total

                    trailing_stop_breaches_total.labels(
                        symbol=p.symbol,
                        strategy_id=p.strategy_id,
                    ).inc()
                except Exception:  # noqa: BLE001
                    pass

    return out
