"""Volume-expansion breakout — operator-approved R3 family simulator.

Reference: ``docs/research/2026-05-11-vol-expansion-breakout-research.md``.

H0/H1 was passed at the broad-scan stage (78 clustered events over 5
years on ETH-USDT 1h, median +168.7 bps gross vs 30 bps cost; see
``docs/research/2026-05-11-book-grounded-alpha-exploration-h0-h1.md``).

Edge mechanism: Wyckoff "accumulation → markup" phase transition.
A bar with suppressed volume (institutional accumulation; price drifts
quietly) is followed by a bar with surge volume that breaks the recent
range. Direction is locked LONG only — the broad scan confirmed shorts
fail H0 systematically due to crypto's 5-year uptrend bias.

V1 lock (do NOT change without a new brief):
* LONG only.
* ETH-USDT (multi-symbol is v2).
* 1h interval.
* 72-bar (3-day) time-stop hold.
* 5% per-leg adverse stop.
* 24-bar cooldown after exit.
* 5% of equity per trade.

Look-ahead-bias avoidance: rolling stats use windows STRICTLY EXCLUSIVE
of the current bar `t`. The current bar's own volume cannot inflate
its own percentile rank.

This module is intentionally self-contained — it does NOT import from
``liquidation_cascade.py`` or ``perp_spot_basis.py``, mirroring Phase 3
discipline of keeping each family's BT path decoupled. Reuse via copy
is the right tradeoff vs introducing a coupling that constrains future
revisions.

Authoritative spec: the brief. If this module disagrees with the brief,
the brief is correct; fix the code.
"""

from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Public value types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VolExpansionBreakoutParams:
    """User-tunable parameters for the volume-expansion breakout strategy.

    Default values are the v1 lock in the research brief §3. Parameter
    bounds for future mutator/TPE tuning live in the brief §3 table.
    """

    vol_pct_lookback_bars: int = 720
    """Lookback bars for volume percentile rolling window. Default = 720
    (30 days of 1h bars). Window is EXCLUSIVE of current bar."""

    compression_pct_threshold: float = 0.30
    """Prior bar must have ``vol_pct < compression_pct_threshold``."""

    expansion_pct_threshold: float = 0.90
    """Current bar must have ``vol_pct > expansion_pct_threshold``."""

    breakout_lookback_bars: int = 20
    """N-bar rolling high window for breakout reference. Exclusive of t."""

    time_stop_bars: int = 72
    """Maximum holding period. After this many bars since entry, force
    close at the bar's close. Default = 72 (3 days on 1h)."""

    per_leg_stop_pct: float = 0.05
    """Stop-loss threshold as a fraction of entry price. If the close
    drops ``> per_leg_stop_pct`` below entry, force-close at the stop
    level (pessimistic — close at the worst price)."""

    position_pct: float = 0.05
    """Per-trade notional as a fraction of equity. ``5%`` matches the
    sizing convention of `funding_arb` and `tsmom` in this platform."""

    cooldown_bars: int = 24
    """Bars after a trade closes during which no new entry can fire.
    Prevents serial-correlated overtrading during sustained dispersion."""


@dataclass(frozen=True)
class VolExpansionBreakoutTrade:
    """One closed volume-expansion-breakout trade.

    V1 has only one side: ``'long'``.
    """

    side: str
    """``'long'`` in v1. Reserved for future short-side variant."""

    entry_idx: int
    exit_idx: int
    entry_price: float
    exit_price: float
    quantity: float
    direction_pnl: float
    """Gross direction P&L (no costs)."""
    total_pnl: float
    """``direction_pnl - costs``. Costs charged on entry + exit notionals."""

    exit_reason: str
    """``'time_stop'`` | ``'per_leg_stop'`` | ``'end_of_series'``."""

    entry_vol_pct_prev: float
    """Prior bar's volume percentile at entry — for post-hoc analysis."""
    entry_vol_pct: float
    """Entry bar's volume percentile — for post-hoc analysis."""


# ---------------------------------------------------------------------------
# Signal helpers
# ---------------------------------------------------------------------------


def compute_vol_percentile(volumes: list[float], t: int, window: int) -> float | None:
    """Percentile rank of ``volumes[t]`` within ``volumes[t-window:t]``
    (EXCLUSIVE of t).

    Returns ``None`` when:
    * insufficient history (``t < window``)
    * the rolling window has zero valid samples

    Same window semantics as the H1 diagnostic — exactly so the
    simulator's signal count matches the pre-flight count when the
    same data is fed in.
    """
    if t < window:
        return None
    current = volumes[t]
    win = volumes[t - window : t]
    if not win:
        return None
    # Fraction of past values STRICTLY BELOW current.
    return sum(1 for v in win if v < current) / len(win)


def rolling_max_high(highs: list[float], t: int, n: int) -> float | None:
    """Maximum of ``highs[t-n:t]`` (EXCLUSIVE of t). None during warmup."""
    if t < n:
        return None
    return max(highs[t - n : t])


def detect_signal(
    *,
    volumes: list[float],
    highs: list[float],
    closes: list[float],
    t: int,
    params: VolExpansionBreakoutParams,
) -> bool:
    """Pure helper — returns True if all 3 entry conditions hold at bar ``t``.

    1. Prior bar's volume percentile < compression_pct_threshold
    2. Current bar's volume percentile > expansion_pct_threshold
    3. closes[t] > max(highs[t-20:t])  (range breakout, EXCLUSIVE of t)
    """
    if t < 1:
        return False
    vol_pct_prev = compute_vol_percentile(volumes, t - 1, params.vol_pct_lookback_bars)
    if vol_pct_prev is None or vol_pct_prev >= params.compression_pct_threshold:
        return False
    vol_pct_t = compute_vol_percentile(volumes, t, params.vol_pct_lookback_bars)
    if vol_pct_t is None or vol_pct_t <= params.expansion_pct_threshold:
        return False
    breakout_level = rolling_max_high(highs, t, params.breakout_lookback_bars)
    if breakout_level is None:
        return False
    return closes[t] > breakout_level


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


def simulate_vol_expansion_breakout(
    *,
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[float],
    candle_close_times_ms: list[int],
    params: VolExpansionBreakoutParams,
    initial_capital: float = 100_000.0,
    slippage_bps: float = 5.0,
    fee_rate_bps: float = 10.0,
    regime_history: list[str] | None = None,
    regime_filter: frozenset[str] | None = None,
) -> tuple[list[VolExpansionBreakoutTrade], float, list[float]]:
    """Simulate volume-expansion-breakout LONG trades over 1h candles.

    Per-bar logic:

    1. If a position is OPEN, check exits in pessimistic order:
       - **per-leg stop** (worst-case close at stop level)
       - **time stop** (close at this bar's close)
       The exit happens THIS bar; no signal evaluation when in position.
    2. If a position is CLOSED and past warmup and past cooldown:
       - Evaluate signal via :func:`detect_signal`.
       - If signal fires AND regime filter (if any) allows the bar, open
         at this bar's close.
    3. Mark equity to market at this bar's close.

    Returns ``(trades, final_equity, equity_curve)``. ``equity_curve``
    has length ``len(closes)`` so the caller can align it with candle
    timestamps.

    Regime gating contract (matches `funding_arb` / `liquidation_cascade`
    / `perp_spot_basis`): pass BOTH ``regime_history`` AND
    ``regime_filter``, or NEITHER.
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
    use_regime_filter = regime_filter is not None and regime_history is not None
    if (regime_filter is None) != (regime_history is None):
        raise ValueError("regime_filter and regime_history must both be provided or both omitted")
    if use_regime_filter and regime_history is not None and len(regime_history) != n:
        raise ValueError("regime_history length must equal closes length when regime filter is in use")

    cost_rate = (slippage_bps + fee_rate_bps) / 10_000.0
    trades: list[VolExpansionBreakoutTrade] = []
    equity = initial_capital
    equity_curve: list[float] = [initial_capital] * n

    # Position state
    in_position = False
    entry_idx = -1
    entry_price = 0.0
    quantity = 0.0
    entry_vol_pct_prev = 0.0
    entry_vol_pct = 0.0
    bars_until_eligible = 0

    # Minimum bar index before any signal can fire (need vol-pct warmup
    # plus breakout-window warmup, whichever is larger).
    min_t_for_signal = max(
        params.vol_pct_lookback_bars + 1,
        params.breakout_lookback_bars,
    )

    for t in range(n):
        # Step 1: if in a position, evaluate exits.
        if in_position:
            stop_level = entry_price * (1.0 - params.per_leg_stop_pct)
            per_leg_stop_hit = closes[t] <= stop_level
            time_stop_hit = (t - entry_idx) >= params.time_stop_bars

            exit_reason: str | None = None
            exit_price = closes[t]

            if per_leg_stop_hit:
                # Pessimistic: close at the stop level itself.
                exit_reason = "per_leg_stop"
                exit_price = stop_level
            elif time_stop_hit:
                exit_reason = "time_stop"

            if exit_reason is not None:
                direction_pnl = (exit_price - entry_price) * quantity
                entry_notional = entry_price * quantity
                exit_notional = exit_price * quantity
                costs = (entry_notional + exit_notional) * cost_rate
                total_pnl = direction_pnl - costs
                equity += total_pnl
                trades.append(
                    VolExpansionBreakoutTrade(
                        side="long",
                        entry_idx=entry_idx,
                        exit_idx=t,
                        entry_price=entry_price,
                        exit_price=exit_price,
                        quantity=quantity,
                        direction_pnl=direction_pnl,
                        total_pnl=total_pnl,
                        exit_reason=exit_reason,
                        entry_vol_pct_prev=entry_vol_pct_prev,
                        entry_vol_pct=entry_vol_pct,
                    )
                )
                in_position = False
                entry_idx = -1
                entry_price = 0.0
                quantity = 0.0
                entry_vol_pct_prev = 0.0
                entry_vol_pct = 0.0
                bars_until_eligible = params.cooldown_bars

        # Step 2: mark equity at this bar.
        if in_position:
            unrealized = (closes[t] - entry_price) * quantity
            equity_curve[t] = equity + unrealized
        else:
            equity_curve[t] = equity

        # Step 3: maybe open new position.
        if in_position:
            continue
        if t < min_t_for_signal:
            continue
        if bars_until_eligible > 0:
            bars_until_eligible -= 1
            continue
        if use_regime_filter:
            assert regime_history is not None and regime_filter is not None
            if regime_history[t] not in regime_filter:
                continue

        if not detect_signal(
            volumes=volumes,
            highs=highs,
            closes=closes,
            t=t,
            params=params,
        ):
            continue

        # Open the position.
        c = closes[t]
        if c <= 0:
            continue
        leg_notional = equity * params.position_pct
        if leg_notional <= 0:
            continue
        qty = leg_notional / c
        if qty <= 0:
            continue

        in_position = True
        entry_idx = t
        entry_price = c
        quantity = qty
        # Record entry-side stats for post-hoc analysis.
        prev_vp = compute_vol_percentile(volumes, t - 1, params.vol_pct_lookback_bars)
        cur_vp = compute_vol_percentile(volumes, t, params.vol_pct_lookback_bars)
        entry_vol_pct_prev = prev_vp if prev_vp is not None else 0.0
        entry_vol_pct = cur_vp if cur_vp is not None else 0.0

    # End-of-series force-close at last bar's close.
    if in_position:
        t = n - 1
        exit_price = closes[t]
        direction_pnl = (exit_price - entry_price) * quantity
        entry_notional = entry_price * quantity
        exit_notional = exit_price * quantity
        costs = (entry_notional + exit_notional) * cost_rate
        total_pnl = direction_pnl - costs
        equity += total_pnl
        trades.append(
            VolExpansionBreakoutTrade(
                side="long",
                entry_idx=entry_idx,
                exit_idx=t,
                entry_price=entry_price,
                exit_price=exit_price,
                quantity=quantity,
                direction_pnl=direction_pnl,
                total_pnl=total_pnl,
                exit_reason="end_of_series",
                entry_vol_pct_prev=entry_vol_pct_prev,
                entry_vol_pct=entry_vol_pct,
            )
        )
        equity_curve[t] = equity

    return trades, equity, equity_curve
