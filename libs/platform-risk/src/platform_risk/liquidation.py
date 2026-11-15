"""Leveraged-position liquidation / margin model.

The backtest engine and the leverage-research scripts historically had **no
liquidation model**: a position's P&L was tracked as ``equity += pnl`` (core
simulators) or ``cumsum(unit_pnl × leverage)`` (research ``wf_compare`` scripts),
neither of which floors a leveraged loss at the posted margin. That produced
physically-impossible drawdowns (e.g. ``-3578%``) in the adaptive-exits / dynamic-
leverage studies — numbers that silently assumed an account could lose 35× its
equity and keep trading. Every leverage and exit comparison graded against those
numbers was, in effect, graded in a world without ruin.

This module is the canonical, pure primitive that fixes that. Three facts it
encodes that the old code did not:

1. **A leveraged loss cannot exceed the posted margin** — return on margin is
   floored at ``-1.0`` (-100%).
2. **Intrabar liquidation is irreversible** — if the bar's worst price breaches
   the liquidation price, the position is force-closed at -100% even if the bar
   later recovers (the exit/close price is irrelevant once liquidated).
3. **A drawdown is bounded to ``[0, 1]``** — you cannot draw down more than
   everything.

Model: Binance USDⓈ-M **isolated-margin** approximation. Liquidation occurs when
the unrealised loss consumes the initial margin net of the maintenance margin,
i.e. an adverse move of ``(1/leverage − maintenance_margin_rate)`` from entry.
Cross-margin, funding accrual, and tiered maintenance brackets are intentionally
out of scope — this is a conservative, closed-form first-cut that callers can
refine per-symbol via ``maintenance_margin_rate``.

Pure stdlib — no NumPy — matching the style of ``deflated_sharpe.py`` and
``buckets.py``. All functions are side-effect free and fully unit-testable.
"""

from __future__ import annotations

from collections.abc import Sequence

#: Default maintenance-margin rate. ~0.5% is a conservative mid-point for the
#: BTC/ETH/major USDⓈ-M perps we trade (Binance tier-1 maintenance is ~0.4%,
#: rising with notional). Callers should override per-symbol for precision.
DEFAULT_MAINTENANCE_MARGIN_RATE = 0.005

_VALID_SIDES = ("long", "short")


def _validate(entry_price: float, leverage: float, side: str) -> None:
    """Reject the inputs that have no sensible liquidation interpretation."""
    if entry_price <= 0:
        raise ValueError(f"entry_price must be positive, got {entry_price}")
    if leverage <= 0:
        raise ValueError(f"leverage must be positive, got {leverage}")
    if side not in _VALID_SIDES:
        raise ValueError(f"side must be one of {_VALID_SIDES}, got {side!r}")


def liquidation_price(
    *,
    entry_price: float,
    leverage: float,
    side: str,
    maintenance_margin_rate: float = DEFAULT_MAINTENANCE_MARGIN_RATE,
) -> float:
    """Price at which an isolated-margin position is force-closed.

    long:  ``entry × (1 − 1/leverage + mmr)``
    short: ``entry × (1 + 1/leverage − mmr)``

    The adverse move to liquidation is ``(1/leverage − mmr)`` — so higher
    leverage moves the liquidation price closer to entry.
    """
    _validate(entry_price, leverage, side)
    adverse_move = (1.0 / leverage) - maintenance_margin_rate
    if side == "long":
        return entry_price * (1.0 - adverse_move)
    return entry_price * (1.0 + adverse_move)


def is_liquidated(
    *,
    entry_price: float,
    extreme_price: float,
    leverage: float,
    side: str,
    maintenance_margin_rate: float = DEFAULT_MAINTENANCE_MARGIN_RATE,
) -> bool:
    """Whether the worst price reached during the hold triggers liquidation.

    ``extreme_price`` is the bar LOW for a long and the bar HIGH for a short —
    the most adverse price the position saw.
    """
    liq = liquidation_price(
        entry_price=entry_price,
        leverage=leverage,
        side=side,
        maintenance_margin_rate=maintenance_margin_rate,
    )
    if side == "long":
        return extreme_price <= liq
    return extreme_price >= liq


def leveraged_trade_return(
    *,
    entry_price: float,
    exit_price: float,
    leverage: float,
    side: str,
    worst_price: float | None = None,
    maintenance_margin_rate: float = DEFAULT_MAINTENANCE_MARGIN_RATE,
    cost_frac: float = 0.0,
) -> float:
    """Fractional return on posted margin, with liquidation and a -100% floor.

    * If ``worst_price`` is supplied and breaches the liquidation price, the
      position is liquidated → return is ``-1.0`` regardless of ``exit_price``
      (intrabar liquidation is irreversible).
    * Otherwise return is ``side × (exit/entry − 1) × leverage − cost_frac × leverage``,
      floored at ``-1.0`` (a leveraged loss cannot exceed the margin).

    ``cost_frac`` is the round-trip transaction cost as a fraction of NOTIONAL
    (e.g. ``0.003`` = 30 bps); it is multiplied by leverage to express it on the
    margin.
    """
    _validate(entry_price, leverage, side)
    if exit_price <= 0:
        raise ValueError(f"exit_price must be positive, got {exit_price}")

    if worst_price is not None and is_liquidated(
        entry_price=entry_price,
        extreme_price=worst_price,
        leverage=leverage,
        side=side,
        maintenance_margin_rate=maintenance_margin_rate,
    ):
        return -1.0

    sign = 1.0 if side == "long" else -1.0
    raw_move = sign * ((exit_price / entry_price) - 1.0)
    net = (raw_move * leverage) - (cost_frac * leverage)
    return max(net, -1.0)


def max_drawdown_fraction(equity_curve: Sequence[float]) -> float:
    """Peak-to-trough drawdown as a fraction in ``[0, 1]``.

    Unlike a raw ``cumsum(pnl) − peak``, this is equity-relative and **bounded**:
    a curve that touches zero (ruin) returns ``1.0``, and any (buggy) negative
    equity also clamps to ``1.0`` — you cannot draw down more than everything.
    Empty / single-point curves return ``0.0``.
    """
    peak = float("-inf")
    max_dd = 0.0
    for equity in equity_curve:
        if equity > peak:
            peak = equity
        if peak > 0:
            dd = (peak - equity) / peak
            if dd > max_dd:
                max_dd = dd
    return min(max(max_dd, 0.0), 1.0)
