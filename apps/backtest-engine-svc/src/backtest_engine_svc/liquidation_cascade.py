"""Liquidation Cascade Fade — Phase 3 Family 1 simulator.

Pure-computation simulator that implements the signal + entry/exit
math defined in
``docs/research/2026-05-11-liquidation-cascade-research.md``.

Edge mechanism: forced market orders during cascading liquidations
overshoot fair value at the local minimum / maximum. The strategy
fades the overshoot, capturing the recoil over a 24h horizon.

Signal: 5m volume z-score > 3.0 AND |5m close-to-close return| > 2σ
AND funding-rate filter agrees with the cascade direction.

Exit: triple-barrier (TP at +1.5×ATR_14, SL at -1.0×ATR_14, time
stop at 288 bars = 24h).

This module is intentionally self-contained — it does NOT import
from ``triple_barrier.py`` because (a) that module's API targets a
different strategy shape and (b) the brief locks the exact exit
semantics here. Reuse via copy is the right tradeoff vs introducing
a coupling that constrains future revisions.

Authoritative spec: the research brief. If this module disagrees
with the brief, the brief is correct; fix the code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Public value types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LiquidationCascadeParams:
    """User-tunable parameters for the liquidation-cascade strategy.

    Default values are the v1 locked in the research brief
    (``docs/research/2026-05-11-liquidation-cascade-research.md``
    §8). Parameter bounds for TPE/NSGA-II live in §9.
    """

    volume_zscore_threshold: float = 3.0
    """Bar's volume must be at least this many σ above the rolling
    mean to be a cascade-candidate. Range 2.0-4.5 via mutator."""

    return_sigma_threshold: float = 2.0
    """|5m close-to-close return| must exceed this × rolling σ.
    Sign of the return determines fade direction (negative → long
    fade; positive → short fade)."""

    funding_filter_threshold: float = 0.0001
    """|recent funding rate| must exceed this for the signal to
    fire. Funding sign must agree with the inferred liquidated
    side (positive funding → longs liquidated → long fade)."""

    rolling_window_bars: int = 1440
    """Lookback bars for rolling vol-stats. Default = 5 days × 24h ×
    12 bars/h. Structural; NOT in mutator bounds."""

    atr_period: int = 14
    """ATR period for exit distances. Standard convention; not
    tuned."""

    take_profit_atr_multiple: float = 1.5
    stop_loss_atr_multiple: float = 1.0
    time_stop_bars: int = 288


@dataclass(frozen=True)
class LiquidationCascadeTrade:
    """One closed cascade-fade trade."""

    side: str
    """``'long'`` (fade after over-sold cascade) or ``'short'``
    (fade after over-bought cascade)."""

    entry_idx: int
    exit_idx: int
    entry_price: float
    exit_price: float
    quantity: float
    direction_pnl: float
    """Gross P&L from price move (no fees / slippage)."""

    total_pnl: float
    """``direction_pnl - costs``. Costs charged on both legs of the
    round-trip."""

    exit_reason: str
    """``'take_profit'`` | ``'stop_loss'`` | ``'time_stop'``."""

    atr_at_entry: float
    """ATR_14 value at entry; used for the per-trade exit
    distances. Recorded for post-hoc analysis."""


# ---------------------------------------------------------------------------
# Signal helpers
# ---------------------------------------------------------------------------


def _events_at_or_before(times_ms: list[int], target_ms: int) -> int:
    """Linear-scan binary-search-style count of events ≤ target_ms.

    Assumes ``times_ms`` is sorted ascending. Returns the 1-based
    index of the latest in-range event (= count of events that have
    already happened by ``target_ms``). Used to look up the most-
    recent funding rate strictly before a candle's close.

    Linear scan is fine here because callers iterate the candle
    array forward in time and pass a monotonically increasing
    ``target_ms`` — the inner loop is amortized O(n_funding) across
    the whole simulation, not per-bar.
    """
    n = 0
    for t in times_ms:
        if t <= target_ms:
            n += 1
        else:
            break
    return n


def _atr(highs: list[float], lows: list[float], closes: list[float], period: int, end_idx: int) -> float | None:
    """Simple-moving-average ATR_period ending at ``end_idx`` (inclusive).

    Returns ``None`` if there's insufficient history (fewer than
    ``period + 1`` bars available before/at ``end_idx``).

    Conventional ATR: true_range[i] = max(high-low, |high - prev_close|,
    |low - prev_close|). SMA of TR over ``period`` bars.
    """
    if end_idx < period:
        return None
    if len(highs) <= end_idx or len(lows) <= end_idx or len(closes) <= end_idx:
        return None
    trs: list[float] = []
    for i in range(end_idx - period + 1, end_idx + 1):
        if i <= 0:
            continue
        prev_close = closes[i - 1]
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - prev_close),
            abs(lows[i] - prev_close),
        )
        trs.append(tr)
    if not trs:
        return None
    return sum(trs) / len(trs)


def _compute_volume_zscore(volumes: list[float], t: int, window: int) -> float | None:
    """Volume z-score of bar t against the trailing ``window`` bars,
    EXCLUSIVE of t (to avoid look-ahead).

    Returns ``None`` when the window is degenerate (insufficient
    history OR zero std).
    """
    if t < window:
        return None
    win = volumes[t - window : t]
    n = len(win)
    if n < 2:
        return None
    mean_v = sum(win) / n
    var_v = sum((v - mean_v) ** 2 for v in win) / (n - 1)
    std_v = math.sqrt(var_v)
    if std_v <= 0:
        return None
    return (volumes[t] - mean_v) / std_v


def _compute_return_zscore(closes: list[float], t: int, window: int) -> float | None:
    """5m close-to-close return of bar t scaled by rolling std over
    the trailing ``window`` returns, EXCLUSIVE of t.

    Window of RETURNS — so we need ``window + 1`` closes (which
    gives ``window`` returns) before t.

    Returns ``None`` when degenerate.
    """
    if t < window + 1:
        return None
    if closes[t - 1] <= 0:
        return None
    current_return = (closes[t] - closes[t - 1]) / closes[t - 1]
    # Compute returns over window before t (exclusive of t).
    returns: list[float] = []
    for i in range(t - window, t):
        if i <= 0:
            continue
        if closes[i - 1] <= 0:
            continue
        returns.append((closes[i] - closes[i - 1]) / closes[i - 1])
    n = len(returns)
    if n < 2:
        return None
    mean_r = sum(returns) / n
    var_r = sum((r - mean_r) ** 2 for r in returns) / (n - 1)
    std_r = math.sqrt(var_r)
    if std_r <= 0:
        return None
    return current_return / std_r


def detect_cascade_signal(
    *,
    closes: list[float],
    volumes: list[float],
    funding_rate: float,
    t: int,
    params: LiquidationCascadeParams,
) -> str | None:
    """Pure helper. Returns ``'long'``, ``'short'``, or ``None``.

    Used by both the BT simulator and the per-bar evaluator so the
    signal math is identical (research brief §3, locked).

    Long fade conditions:
        volume_zscore_t > volume_zscore_threshold
        AND return_zscore_t < -return_sigma_threshold
        AND funding_rate > +funding_filter_threshold

    Short fade conditions: same with signs reversed for return + funding.
    """
    vol_z = _compute_volume_zscore(volumes, t, params.rolling_window_bars)
    if vol_z is None or vol_z <= params.volume_zscore_threshold:
        return None
    ret_z = _compute_return_zscore(closes, t, params.rolling_window_bars)
    if ret_z is None:
        return None
    # LONG fade: negative return + positive funding
    if ret_z < -params.return_sigma_threshold and funding_rate > params.funding_filter_threshold:
        return "long"
    # SHORT fade: positive return + negative funding
    if ret_z > params.return_sigma_threshold and funding_rate < -params.funding_filter_threshold:
        return "short"
    return None


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


def simulate_liquidation_cascade(
    *,
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[float],
    candle_close_times_ms: list[int],
    funding_rates: list[float],
    funding_times_ms: list[int],
    params: LiquidationCascadeParams,
    initial_capital: float = 100_000.0,
    slippage_bps: float = 5.0,
    fee_rate_bps: float = 10.0,
    position_pct: float = 0.03,
    regime_history: list[str] | None = None,
    regime_filter: frozenset[str] | None = None,
) -> tuple[list[LiquidationCascadeTrade], float, list[float]]:
    """Simulate cascade-fade trades over a 5-minute candle history.

    Per-bar logic:

    1. If a position is OPEN, mark-to-market on this bar's high/low:
       check TP, then SL (pessimistic ordering — SL wins on same-bar
       TP/SL collision), then time stop.
    2. If a position is OPEN and regime filter excludes this bar:
       still mark-to-market, but don't close on signal.
    3. If a position is CLOSED, check signal:
       - regime_filter applies (skip bars not in the set)
       - compute volume z-score, return z-score from rolling
         windows ending at t-1 (exclusive of current bar)
       - lookup funding rate at-or-before this bar's close_time
       - if all three filters fire, open position at this bar's CLOSE

    Returns (trades, final_equity, equity_curve). equity_curve has
    length len(closes) so the caller can align with candle
    timestamps for plotting / DSR.

    Regime gating: same contract as funding_arb.py — pass BOTH
    regime_history AND regime_filter, or NEITHER.
    """
    # ---- Input validation ----
    n = len(closes)
    if n == 0:
        return ([], initial_capital, [])
    for name, arr in (
        ("opens", opens),
        ("highs", highs),
        ("lows", lows),
        ("volumes", volumes),
        ("candle_close_times_ms", candle_close_times_ms),
    ):
        if len(arr) != n:
            raise ValueError(f"{name} length {len(arr)} != closes length {n}")
    if len(funding_rates) != len(funding_times_ms):
        raise ValueError("funding_rates and funding_times_ms must be the same length")

    use_regime_filter = regime_filter is not None and regime_history is not None
    if (regime_filter is None) != (regime_history is None):
        raise ValueError("regime_filter and regime_history must both be provided or both omitted")
    if use_regime_filter and regime_history is not None and len(regime_history) != n:
        raise ValueError("regime_history length must equal closes length when regime filter is in use")

    cost_rate = (slippage_bps + fee_rate_bps) / 10_000.0
    trades: list[LiquidationCascadeTrade] = []
    equity = initial_capital
    equity_curve: list[float] = [initial_capital] * n

    # Position state
    side: str | None = None  # 'long' | 'short' | None
    entry_idx = -1
    entry_price = 0.0
    quantity = 0.0
    take_profit = 0.0
    stop_loss = 0.0
    atr_at_entry = 0.0

    # We need at least rolling_window_bars+1 bars before any signal
    # can fire. Mark warmup bars in the equity curve as initial_capital.
    min_t_for_signal = params.rolling_window_bars + 1

    for t in range(n):
        # Step 1: mark-to-market existing position + check exits.
        if side is not None:
            # Check exits via this bar's high/low (path-dependent).
            tp_hit = (highs[t] >= take_profit) if side == "long" else (lows[t] <= take_profit)
            sl_hit = (lows[t] <= stop_loss) if side == "long" else (highs[t] >= stop_loss)
            time_stop_hit = (t - entry_idx) >= params.time_stop_bars

            exit_reason: str | None = None
            exit_price = closes[t]

            if tp_hit and sl_hit:
                # Pessimistic ordering: SL wins on same-bar collision.
                exit_reason = "stop_loss"
                exit_price = stop_loss
            elif sl_hit:
                exit_reason = "stop_loss"
                exit_price = stop_loss
            elif tp_hit:
                exit_reason = "take_profit"
                exit_price = take_profit
            elif time_stop_hit:
                exit_reason = "time_stop"
                exit_price = closes[t]

            if exit_reason is not None:
                # Close position.
                if side == "long":
                    direction_pnl = (exit_price - entry_price) * quantity
                else:
                    direction_pnl = (entry_price - exit_price) * quantity
                # Costs: open + close legs, each charged on absolute notional.
                open_cost = entry_price * quantity * cost_rate
                close_cost = exit_price * quantity * cost_rate
                total_pnl = direction_pnl - open_cost - close_cost
                equity += total_pnl
                trades.append(
                    LiquidationCascadeTrade(
                        side=side,
                        entry_idx=entry_idx,
                        exit_idx=t,
                        entry_price=entry_price,
                        exit_price=exit_price,
                        quantity=quantity,
                        direction_pnl=direction_pnl,
                        total_pnl=total_pnl,
                        exit_reason=exit_reason,
                        atr_at_entry=atr_at_entry,
                    )
                )
                side = None
                entry_idx = -1
                entry_price = 0.0
                quantity = 0.0
                take_profit = 0.0
                stop_loss = 0.0
                atr_at_entry = 0.0

        # Step 2: mark equity for this bar (post-exit if exit happened).
        # If a position is still open, mark-to-market at this bar's close.
        if side is not None:
            if side == "long":
                unrealized = (closes[t] - entry_price) * quantity
            else:
                unrealized = (entry_price - closes[t]) * quantity
            equity_curve[t] = equity + unrealized
        else:
            equity_curve[t] = equity

        # Step 3: check entry signal if flat AND past warmup AND regime OK.
        if side is not None:
            continue
        if t < min_t_for_signal:
            continue
        if use_regime_filter:
            assert regime_history is not None and regime_filter is not None
            if regime_history[t] not in regime_filter:
                continue

        # Lookup funding rate at-or-before this bar's close.
        n_funding_seen = _events_at_or_before(funding_times_ms, candle_close_times_ms[t])
        funding_rate_at_t = funding_rates[n_funding_seen - 1] if n_funding_seen > 0 else 0.0

        signal = detect_cascade_signal(
            closes=closes,
            volumes=volumes,
            funding_rate=funding_rate_at_t,
            t=t,
            params=params,
        )
        if signal is None:
            continue

        # ATR_14 at entry.
        atr = _atr(highs=highs, lows=lows, closes=closes, period=params.atr_period, end_idx=t)
        if atr is None or atr <= 0:
            continue

        # Open position at this bar's close.
        position_budget = equity * position_pct
        if position_budget <= 0:
            continue
        qty = position_budget / closes[t]
        if qty <= 0:
            continue

        side = signal
        entry_idx = t
        entry_price = closes[t]
        quantity = qty
        atr_at_entry = atr
        if side == "long":
            take_profit = entry_price + params.take_profit_atr_multiple * atr
            stop_loss = entry_price - params.stop_loss_atr_multiple * atr
        else:
            take_profit = entry_price - params.take_profit_atr_multiple * atr
            stop_loss = entry_price + params.stop_loss_atr_multiple * atr

    # Final mark: if a position is open at the last bar, close at close.
    if side is not None:
        t = n - 1
        exit_price = closes[t]
        if side == "long":
            direction_pnl = (exit_price - entry_price) * quantity
        else:
            direction_pnl = (entry_price - exit_price) * quantity
        open_cost = entry_price * quantity * cost_rate
        close_cost = exit_price * quantity * cost_rate
        total_pnl = direction_pnl - open_cost - close_cost
        equity += total_pnl
        trades.append(
            LiquidationCascadeTrade(
                side=side,
                entry_idx=entry_idx,
                exit_idx=t,
                entry_price=entry_price,
                exit_price=exit_price,
                quantity=quantity,
                direction_pnl=direction_pnl,
                total_pnl=total_pnl,
                exit_reason="end_of_series",
                atr_at_entry=atr_at_entry,
            )
        )
        equity_curve[t] = equity

    return trades, equity, equity_curve
