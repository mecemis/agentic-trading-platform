"""Time-Series Momentum (TSMOM) strategy.

Reference: Moskowitz, Ooi, Pedersen, "Time series momentum",
Journal of Financial Economics 104 (2012); Chan, *Algorithmic
Trading: Winning Strategies and Their Rationale* (2013), Chapter 6
("Trading on Trend Following").

Algorithm
---------
For each rebalance bar:

1. Compute the past N-bar return ``r = close_t / close_{t-N} - 1``.
2. If ``r > entry_threshold``: go LONG.
   If ``r < -entry_threshold``: go SHORT.
   Else: flat.
3. Size inversely to recent realised volatility (vol scaling) so the
   ex-ante strategy volatility tracks ``target_annual_vol``::

       leverage = clip(target_annual_vol / realised_annual_vol, 0, 2)
       notional = equity * 0.5 * leverage

   Cap of ``2x`` matches Moskowitz/Pedersen's risk parity framing —
   never lever beyond a reasonable bound when realised vol collapses.

When the signal flips (long -> short or short -> long) the existing
position is closed at the bar's close and the opposite is opened in
the same bar. Holding-until-flip is the canonical TSMOM exit; the
triple-barrier framework is intentionally not layered on top here so
the family remains a pure trend-following baseline.

Implementation notes
--------------------
* Pure Python — no numpy / scipy / pandas. The only stdlib import is
  ``math`` (for ``sqrt`` in the volatility annualisation).
* All public value types are ``@dataclass(frozen=True)``.
* No clock or I/O — fully unit-testable from a list of floats.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Public value types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TsmomParams:
    """User-tunable parameters for the time-series momentum strategy."""

    lookback_bars: int = 168
    """Past-return window (in bars). Default 168 = one week of 1h
    candles, matching the persistence band emphasised by Moskowitz et
    al. and Chan §6 for crypto-style risk assets."""

    entry_threshold: float = 0.0
    """Absolute return threshold for entering a position. Zero
    reproduces the textbook sign rule; a small positive value (e.g.
    0.01) acts as a noise filter against weakly trending bars."""

    vol_lookback_bars: int = 24
    """Window length used to estimate realised volatility for sizing.
    Default 24 bars = one day at 1h candles."""

    target_annual_vol: float = 0.15
    """Target ex-ante annualised volatility. Standard institutional
    setting in Moskowitz/Pedersen; 0.15 means we aim for ~15% annual
    standard deviation of strategy returns."""

    bars_per_year: int = 24 * 365
    """Annualisation constant. Defaults to 1h candles (8760 bars/year);
    override for other bar widths so the vol estimate stays calibrated."""

    rebalance_every_bars: int = 24
    """Signal is re-evaluated every N bars. Default 24 = once a day on
    1h candles. Daily rebalance is the institutional norm and avoids
    over-trading in the no-edge regime."""


@dataclass(frozen=True)
class TsmomTrade:
    """One closed TSMOM trade."""

    side: str
    """``'long'`` or ``'short'``."""

    entry_idx: int
    exit_idx: int
    entry_price: float
    exit_price: float
    quantity: float
    """Number of base-asset units. Set by the vol-scaled sizing rule
    at entry; held constant through the trade."""

    pnl: float
    """Net PnL after slippage + fees on both legs."""

    exit_reason: str
    """``'signal_flip'`` (close because the signal changed) or
    ``'end_of_data'`` (force-close at the last bar)."""


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------


def compute_lookback_return(
    closes: list[float],
    idx: int,
    lookback: int,
) -> float | None:
    """Return ``closes[idx] / closes[idx - lookback] - 1``.

    Returns ``None`` when the index is out of range or the lookback
    window walks off the start of the series. Also returns ``None``
    for non-positive past prices (defensive against bad data) so
    callers do not have to guard against division by zero.
    """
    if idx < lookback or idx >= len(closes):
        return None
    past = closes[idx - lookback]
    current = closes[idx]
    if past <= 0:
        return None
    return (current / past) - 1.0


def compute_realized_vol_annual(
    closes: list[float],
    idx: int,
    lookback: int,
    bars_per_year: int,
) -> float | None:
    """Annualised stdev of period returns over the last ``lookback`` bars.

    Uses the sample (Bessel-corrected) variance so it agrees with
    ``numpy.std(ddof=1)`` and Chan §6 conventions.

    Returns ``None`` when there is insufficient history to form at
    least 2 valid period returns, or when all returns are dropped due
    to non-positive prior closes.
    """
    if idx < lookback or idx >= len(closes):
        return None

    rets: list[float] = []
    for i in range(idx - lookback + 1, idx + 1):
        if i == 0:
            continue
        prev = closes[i - 1]
        if prev <= 0:
            continue
        rets.append((closes[i] / prev) - 1.0)

    if len(rets) < 2:
        return None

    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var * bars_per_year)


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


def simulate_tsmom(
    closes: list[float],
    timestamps: list[str],
    params: TsmomParams,
    *,
    initial_capital: float = 100_000.0,
    slippage_bps: float = 5.0,
    fee_rate_bps: float = 10.0,
    regime_history: list[str] | None = None,
    regime_filter: frozenset[str] | None = None,
) -> tuple[list[TsmomTrade], float, list[float]]:
    """Run TSMOM. Returns ``(trades, final_equity, equity_curve)``.

    Sizing rule (Moskowitz/Pedersen 2012, "risk parity")::

        leverage = min(target_annual_vol / realised_annual_vol, 2.0)
        notional = equity * 0.5 * leverage
        quantity = notional / current_close

    The ``0.5`` base-budget plus the ``2.0`` cap means the strategy
    can briefly run at ``1.0x`` notional gross when realised vol
    collapses, but never above. When realised vol cannot be estimated
    (warm-up bars) the position is simply not opened — degrading
    gracefully to a flat allocation rather than guessing.

    Costs (slippage + fees) are charged on both legs of each round-
    trip in basis points of notional. The per-leg rate is
    ``slippage_bps + fee_rate_bps``.

    ``timestamps`` is currently used only for length validation — the
    return tuple omits a dated equity curve so the runner can attach
    timestamps from its candle list. This matches the
    :func:`simulate_pairs_trading` contract.

    Regime gating (Tier 1, PR #50 — same shape as funding_arb's PR #49)
    -------------------------------------------------------------------
    When ``regime_filter`` is provided (with ``regime_history`` matching
    ``closes`` length), signal evaluation is skipped on bars whose
    regime is NOT in the filter set. The simulator still marks-to-
    market open positions on every bar — a position opened in a
    matching regime stays open across non-matching bars, the strategy
    just doesn't open new positions or flip during them. This matches
    production behavior where the decision agent gates emission via
    ``regime_compatibility``.

    The two regime-related parameters must be used together: pass
    BOTH or NEITHER. Passing only one raises ValueError. When both
    are None (default), behavior is unchanged from prior versions.
    """
    if len(closes) != len(timestamps):
        raise ValueError("closes and timestamps must have the same length")

    # Regime-filter validation. The two args travel together.
    use_regime_filter = regime_filter is not None and regime_history is not None
    if (regime_filter is None) != (regime_history is None):
        raise ValueError("regime_filter and regime_history must both be provided or both omitted")
    if use_regime_filter and regime_history is not None and len(regime_history) != len(closes):
        raise ValueError("regime_history length must equal closes length when regime filter is in use")

    # Need at least one full lookback + one full vol_lookback before
    # the first signal can be computed. The +2 keeps the sliding
    # window valid (one bar prior return + one bar to act on it).
    min_required = max(params.lookback_bars, params.vol_lookback_bars) + 1
    if len(closes) < min_required + 2:
        return ([], initial_capital, [initial_capital] * len(closes))

    cost_rate = (slippage_bps + fee_rate_bps) / 10_000.0

    trades: list[TsmomTrade] = []
    equity = initial_capital
    equity_curve: list[float] = [initial_capital] * min_required

    position = 0  # +1 long, -1 short, 0 flat
    entry_idx = 0
    entry_price = 0.0
    quantity = 0.0

    for t in range(min_required, len(closes)):
        # Only re-check the signal on the rebalance schedule. Between
        # rebalances we hold the existing position and just mark to
        # market.
        is_rebalance = (t - min_required) % params.rebalance_every_bars == 0

        # Regime gating: when a filter is active and this bar's regime
        # is not in the set, skip the signal check entirely. Open
        # positions still mark-to-market below — the strategy simply
        # holds across non-matching bars (production parity).
        if (
            is_rebalance and use_regime_filter and regime_history is not None and regime_history[t] not in regime_filter  # type: ignore[operator]
        ):
            is_rebalance = False

        if is_rebalance:
            r = compute_lookback_return(closes, t, params.lookback_bars)
            vol = compute_realized_vol_annual(
                closes,
                t,
                params.vol_lookback_bars,
                params.bars_per_year,
            )

            new_signal = 0
            if r is not None and r > params.entry_threshold:
                new_signal = +1
            elif r is not None and r < -params.entry_threshold:
                new_signal = -1

            # ----- Signal flip: close existing, open opposite -----
            if new_signal != 0 and new_signal != position:
                if position != 0:
                    trade = _close_tsmom_trade(
                        position=position,
                        entry_idx=entry_idx,
                        entry_price=entry_price,
                        quantity=quantity,
                        exit_idx=t,
                        exit_price=closes[t],
                        cost_rate=cost_rate,
                        exit_reason="signal_flip",
                    )
                    trades.append(trade)
                    equity += trade.pnl

                # Open new position with vol-scaled sizing.
                if vol is not None and vol > 1e-9 and closes[t] > 0:
                    leverage = min(params.target_annual_vol / vol, 2.0)
                    position_budget = equity * 0.5 * leverage
                    quantity = position_budget / closes[t]
                    entry_idx = t
                    entry_price = closes[t]
                    position = new_signal
                else:
                    # Vol estimate unavailable or degenerate price —
                    # stay flat rather than gamble on default sizing.
                    quantity = 0.0
                    position = 0

            # ----- Signal goes flat: close existing -----
            elif new_signal == 0 and position != 0:
                trade = _close_tsmom_trade(
                    position=position,
                    entry_idx=entry_idx,
                    entry_price=entry_price,
                    quantity=quantity,
                    exit_idx=t,
                    exit_price=closes[t],
                    cost_rate=cost_rate,
                    exit_reason="signal_flip",
                )
                trades.append(trade)
                equity += trade.pnl
                position = 0
                quantity = 0.0

        # ----- Mark to market for the equity curve -----
        if position != 0:
            unrealized = (closes[t] - entry_price) * position * quantity
            equity_curve.append(equity + unrealized)
        else:
            equity_curve.append(equity)

    # Force-close any open position at the last bar so trades and
    # final_equity are mutually consistent.
    if position != 0 and len(closes) > 0:
        last_idx = len(closes) - 1
        trade = _close_tsmom_trade(
            position=position,
            entry_idx=entry_idx,
            entry_price=entry_price,
            quantity=quantity,
            exit_idx=last_idx,
            exit_price=closes[last_idx],
            cost_rate=cost_rate,
            exit_reason="end_of_data",
        )
        trades.append(trade)
        equity += trade.pnl
        # Replace the last equity-curve value with the post-close
        # equity so the curve agrees with ``final_equity``.
        if equity_curve:
            equity_curve[-1] = equity

    return trades, equity, equity_curve


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _close_tsmom_trade(
    *,
    position: int,
    entry_idx: int,
    entry_price: float,
    quantity: float,
    exit_idx: int,
    exit_price: float,
    cost_rate: float,
    exit_reason: str,
) -> TsmomTrade:
    """Compute net PnL after costs and build a :class:`TsmomTrade`."""
    pnl_per_unit = (exit_price - entry_price) * position
    gross = pnl_per_unit * quantity

    notional_open = abs(entry_price * quantity)
    notional_close = abs(exit_price * quantity)
    costs = (notional_open + notional_close) * cost_rate
    net = gross - costs

    return TsmomTrade(
        side="long" if position == +1 else "short",
        entry_idx=entry_idx,
        exit_idx=exit_idx,
        entry_price=entry_price,
        exit_price=exit_price,
        quantity=quantity,
        pnl=net,
        exit_reason=exit_reason,
    )
