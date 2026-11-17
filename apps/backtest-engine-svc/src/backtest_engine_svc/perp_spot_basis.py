"""Binance perp-vs-spot basis — Phase 3 Family 2 simulator.

Reference: ``docs/research/2026-05-11-perp-spot-basis-research.md``.
H1 pre-flight passed at 166 trades over 730 days; this simulator
implements the locked v1 signal math + entry/exit semantics so the
H2-H6 gates can run.

Edge mechanism: when Binance USDT-M perp diverges from Binance SPOT
for the same symbol, arbitrage flow eventually compresses the spread.
The strategy captures the price convergence (delta-zero pair) — distinct
from `funding_arb`, which captures the funding-rate cash flow.

V1 lock (do NOT change without a new brief):
* LONG SPOT + SHORT PERP only (z > +2.0). Negative-basis side is v2.
* 1h interval. 168-bar (1 week) rolling window for the z-score.
* Notional-matched legs (delta-zero on USD notional).
* Triple-exit: mean-reversion (z < 0.5), time stop (168 bars), or
  per-leg 3% adverse move. Pessimistic ordering: per-leg stop wins on
  same-bar collisions with mean-reversion.
* 24-bar cooldown between trades.

Look-ahead-bias avoidance: the rolling window for `z_basis_i` is the
basis values at bars ``[i-W, i-1]`` — STRICTLY EXCLUSIVE of `i`. The
current bar's basis cannot poison its own normalising mean/std.

This module is intentionally self-contained — it does NOT import from
``pairs_trading.py`` (a) because the basis-trading exit semantics are
distinct, and (b) to mirror Family 1's discipline of keeping each
family's BT path decoupled. Reuse via copy is the right tradeoff vs
introducing a coupling that constrains future revisions.

Authoritative spec: the research brief. If this module disagrees with
the brief, the brief is correct; fix the code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Public value types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PerpSpotBasisParams:
    """User-tunable parameters for the perp-vs-spot basis strategy.

    Default values are the v1 lock in the research brief §3. Parameter
    bounds for future TPE/NSGA-II tuning live in the brief §3 table.
    """

    rolling_window_bars: int = 168
    """Lookback bars for rolling basis stats. Default = 168 (1 week of
    1h bars). Structural; the brief locks this for v1."""

    entry_z: float = 2.0
    """Z-score threshold for entering the long-spot+short-perp trade.
    Range 1.5-3.0 via future mutator; v1 locked at 2.0."""

    exit_z: float = 0.5
    """Z-score threshold at which mean-reversion is considered complete.
    Trade closes on the first bar where ``z_basis_j < exit_z``."""

    time_stop_bars: int = 168
    """Maximum holding period. After this many bars since entry, force
    close regardless of z. Default = 168 (1 week)."""

    per_leg_stop_pct: float = 0.03
    """Stop-loss threshold per leg as a fraction of entry price. If the
    long-spot leg's price drops ``> per_leg_stop_pct`` OR the
    short-perp leg's price rises ``> per_leg_stop_pct``, the trade is
    force-closed at the worst case (pessimistic ordering)."""

    position_pct: float = 0.05
    """Per-leg notional as a fraction of equity. With ``position_pct =
    0.05`` and equity = $100k, each leg has $5k notional → $10k gross
    exposure / $0 net delta exposure."""

    cooldown_bars: int = 24
    """Bars after a trade closes during which no new entry can fire.
    Prevents serial-correlated overtrading during sustained dispersion."""


@dataclass(frozen=True)
class PerpSpotBasisTrade:
    """One closed perp-vs-spot basis trade — both legs together.

    V1 has only one side: ``'long_spot_short_perp'``. The ``side``
    field is reserved for v2's negative-basis side.
    """

    side: str
    """``'long_spot_short_perp'`` in v1."""

    entry_idx: int
    exit_idx: int
    entry_spot_price: float
    entry_perp_price: float
    exit_spot_price: float
    exit_perp_price: float
    spot_qty: float
    """Units of base asset held long on spot."""
    perp_qty: float
    """Units of base asset held short on perp. Notional-matched to spot
    leg at entry: ``perp_qty * entry_perp_price ≈ spot_qty *
    entry_spot_price``."""

    spot_pnl: float
    """Gross direction P&L on the long-spot leg (no costs)."""
    perp_pnl: float
    """Gross direction P&L on the short-perp leg (no costs)."""
    gross_pnl: float
    """``spot_pnl + perp_pnl``. The convergence P&L before costs."""
    total_pnl: float
    """``gross_pnl - costs``. Costs charged on all four leg notionals
    (entry spot + exit spot + entry perp + exit perp)."""

    exit_reason: str
    """``'mean_reversion'`` | ``'time_stop'`` | ``'per_leg_stop'`` |
    ``'end_of_series'``."""

    entry_z: float
    """``z_basis`` value at entry. Recorded for post-hoc analysis."""


# ---------------------------------------------------------------------------
# Signal helpers
# ---------------------------------------------------------------------------


def compute_basis(perp_close: float, spot_close: float) -> float | None:
    """Single-bar basis: ``(perp - spot) / spot``.

    Returns ``None`` when ``spot_close <= 0`` (degenerate).
    """
    if spot_close <= 0:
        return None
    return (perp_close - spot_close) / spot_close


def compute_basis_zscore(
    perp_closes: list[float],
    spot_closes: list[float],
    t: int,
    window: int,
) -> float | None:
    """Z-score of basis at bar ``t`` against the trailing ``window``
    bars, EXCLUSIVE of t (look-ahead-bias safe).

    Returns ``None`` when:
    * insufficient history (``t < window``)
    * current bar's basis is undefined (spot_close <= 0)
    * window std is zero (degenerate)
    * fewer than 2 valid basis values in the window

    Same window semantics as the H1 diagnostic — exactly so the
    simulator's signal count matches the pre-flight count when the
    same data is fed in.
    """
    if t < window:
        return None
    current_basis = compute_basis(perp_closes[t], spot_closes[t])
    if current_basis is None:
        return None
    # Window of past basis values, exclusive of t.
    window_vals: list[float] = []
    for i in range(t - window, t):
        if i < 0:
            continue
        b = compute_basis(perp_closes[i], spot_closes[i])
        if b is not None:
            window_vals.append(b)
    if len(window_vals) < 2:
        return None
    mean_b = sum(window_vals) / len(window_vals)
    var_b = sum((b - mean_b) ** 2 for b in window_vals) / (len(window_vals) - 1)
    std_b = math.sqrt(var_b)
    if std_b <= 0:
        return None
    return (current_basis - mean_b) / std_b


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


def simulate_perp_spot_basis(
    *,
    perp_closes: list[float],
    spot_closes: list[float],
    candle_close_times_ms: list[int],
    params: PerpSpotBasisParams,
    initial_capital: float = 100_000.0,
    slippage_bps: float = 5.0,
    fee_rate_bps: float = 10.0,
    regime_history: list[str] | None = None,
    regime_filter: frozenset[str] | None = None,
) -> tuple[list[PerpSpotBasisTrade], float, list[float]]:
    """Simulate perp-vs-spot basis trades over aligned 1h candle history.

    Per-bar logic:

    1. If a position is OPEN:
       a. Compute ``z_basis_t`` at this bar.
       b. Check exits in pessimistic order:
          - **per-leg stop**: any leg moved adversely by ``per_leg_stop_pct``.
            Worst-case close (mid-bar at the stop level). Wins on same-bar
            collisions.
          - **time stop**: ``t - entry_idx >= time_stop_bars``. Close at
            this bar's closes.
          - **mean-reversion**: ``z_basis_t < exit_z``. Close at this
            bar's closes.
       c. Mark equity to market.
    2. If a position is CLOSED:
       a. Past warmup AND past cooldown AND (no regime filter OR bar's
          regime in filter) AND ``z_basis_t > entry_z``: open a new trade.
       b. Notional-matched legs:
          ``spot_qty = (equity * position_pct) / entry_spot_close``
          ``perp_qty = (equity * position_pct) / entry_perp_close``
       c. Mark equity to market (post-entry unrealized).

    End-of-series: if a position is still open at the last bar, force
    close at the last bar's closes with reason ``'end_of_series'``.

    Returns ``(trades, final_equity, equity_curve)``. ``equity_curve``
    has length ``len(perp_closes)`` so the caller can align it with
    candle timestamps.

    Regime gating contract (matches funding_arb / liquidation_cascade):
    pass BOTH ``regime_history`` AND ``regime_filter``, or NEITHER.
    """
    # ---- Input validation ----
    n = len(perp_closes)
    if n == 0:
        return ([], initial_capital, [])
    if len(spot_closes) != n:
        raise ValueError(f"spot_closes length {len(spot_closes)} != perp_closes length {n}")
    if len(candle_close_times_ms) != n:
        raise ValueError(f"candle_close_times_ms length {len(candle_close_times_ms)} != perp_closes length {n}")

    use_regime_filter = regime_filter is not None and regime_history is not None
    if (regime_filter is None) != (regime_history is None):
        raise ValueError("regime_filter and regime_history must both be provided or both omitted")
    if use_regime_filter and regime_history is not None and len(regime_history) != n:
        raise ValueError("regime_history length must equal perp_closes length when regime filter is in use")

    cost_rate = (slippage_bps + fee_rate_bps) / 10_000.0
    trades: list[PerpSpotBasisTrade] = []
    equity = initial_capital
    equity_curve: list[float] = [initial_capital] * n

    # Position state — None when flat.
    in_position = False
    entry_idx = -1
    entry_spot_price = 0.0
    entry_perp_price = 0.0
    spot_qty = 0.0
    perp_qty = 0.0
    entry_z_recorded = 0.0
    # Bars to wait after a trade closes before re-entering.
    bars_until_eligible = 0

    min_t_for_signal = params.rolling_window_bars

    for t in range(n):
        # Step 1: if in a position, evaluate exits at this bar.
        if in_position:
            z_t = compute_basis_zscore(perp_closes, spot_closes, t, params.rolling_window_bars)

            spot_t = spot_closes[t]
            perp_t = perp_closes[t]

            # --- Exit condition tests ---
            # Per-leg stop:
            #   long spot stops if spot_t <= entry_spot * (1 - p)
            #   short perp stops if perp_t >= entry_perp * (1 + p)
            spot_stop_level = entry_spot_price * (1.0 - params.per_leg_stop_pct)
            perp_stop_level = entry_perp_price * (1.0 + params.per_leg_stop_pct)
            spot_stop_hit = spot_t <= spot_stop_level
            perp_stop_hit = perp_t >= perp_stop_level
            per_leg_stop_hit = spot_stop_hit or perp_stop_hit

            time_stop_hit = (t - entry_idx) >= params.time_stop_bars
            mean_revert_hit = (z_t is not None) and (z_t < params.exit_z)

            exit_reason: str | None = None
            exit_spot_price = spot_t
            exit_perp_price = perp_t

            if per_leg_stop_hit:
                # Pessimistic: close at the stop level (worst case).
                exit_reason = "per_leg_stop"
                exit_spot_price = spot_stop_level if spot_stop_hit else spot_t
                exit_perp_price = perp_stop_level if perp_stop_hit else perp_t
            elif time_stop_hit:
                exit_reason = "time_stop"
            elif mean_revert_hit:
                exit_reason = "mean_reversion"

            if exit_reason is not None:
                # Compute P&L.
                spot_pnl = (exit_spot_price - entry_spot_price) * spot_qty  # long
                perp_pnl = (entry_perp_price - exit_perp_price) * perp_qty  # short
                gross_pnl = spot_pnl + perp_pnl
                # Costs: 4 leg notionals × cost_rate.
                entry_spot_notional = entry_spot_price * spot_qty
                exit_spot_notional = exit_spot_price * spot_qty
                entry_perp_notional = entry_perp_price * perp_qty
                exit_perp_notional = exit_perp_price * perp_qty
                costs = (
                    entry_spot_notional + exit_spot_notional + entry_perp_notional + exit_perp_notional
                ) * cost_rate
                total_pnl = gross_pnl - costs
                equity += total_pnl
                trades.append(
                    PerpSpotBasisTrade(
                        side="long_spot_short_perp",
                        entry_idx=entry_idx,
                        exit_idx=t,
                        entry_spot_price=entry_spot_price,
                        entry_perp_price=entry_perp_price,
                        exit_spot_price=exit_spot_price,
                        exit_perp_price=exit_perp_price,
                        spot_qty=spot_qty,
                        perp_qty=perp_qty,
                        spot_pnl=spot_pnl,
                        perp_pnl=perp_pnl,
                        gross_pnl=gross_pnl,
                        total_pnl=total_pnl,
                        exit_reason=exit_reason,
                        entry_z=entry_z_recorded,
                    )
                )
                in_position = False
                entry_idx = -1
                entry_spot_price = 0.0
                entry_perp_price = 0.0
                spot_qty = 0.0
                perp_qty = 0.0
                entry_z_recorded = 0.0
                bars_until_eligible = params.cooldown_bars

        # Step 2: mark equity at this bar.
        if in_position:
            spot_t = spot_closes[t]
            perp_t = perp_closes[t]
            unrealized_spot = (spot_t - entry_spot_price) * spot_qty
            unrealized_perp = (entry_perp_price - perp_t) * perp_qty
            equity_curve[t] = equity + unrealized_spot + unrealized_perp
        else:
            equity_curve[t] = equity

        # Step 3: maybe open a new position.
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

        z_t = compute_basis_zscore(perp_closes, spot_closes, t, params.rolling_window_bars)
        if z_t is None or z_t <= params.entry_z:
            continue

        # Open the position. Notional-matched legs.
        spot_t = spot_closes[t]
        perp_t = perp_closes[t]
        if spot_t <= 0 or perp_t <= 0:
            continue
        leg_notional = equity * params.position_pct
        if leg_notional <= 0:
            continue
        s_qty = leg_notional / spot_t
        p_qty = leg_notional / perp_t
        if s_qty <= 0 or p_qty <= 0:
            continue

        in_position = True
        entry_idx = t
        entry_spot_price = spot_t
        entry_perp_price = perp_t
        spot_qty = s_qty
        perp_qty = p_qty
        entry_z_recorded = z_t

    # End-of-series force close.
    if in_position:
        t = n - 1
        exit_spot_price = spot_closes[t]
        exit_perp_price = perp_closes[t]
        spot_pnl = (exit_spot_price - entry_spot_price) * spot_qty
        perp_pnl = (entry_perp_price - exit_perp_price) * perp_qty
        gross_pnl = spot_pnl + perp_pnl
        entry_spot_notional = entry_spot_price * spot_qty
        exit_spot_notional = exit_spot_price * spot_qty
        entry_perp_notional = entry_perp_price * perp_qty
        exit_perp_notional = exit_perp_price * perp_qty
        costs = (entry_spot_notional + exit_spot_notional + entry_perp_notional + exit_perp_notional) * cost_rate
        total_pnl = gross_pnl - costs
        equity += total_pnl
        trades.append(
            PerpSpotBasisTrade(
                side="long_spot_short_perp",
                entry_idx=entry_idx,
                exit_idx=t,
                entry_spot_price=entry_spot_price,
                entry_perp_price=entry_perp_price,
                exit_spot_price=exit_spot_price,
                exit_perp_price=exit_perp_price,
                spot_qty=spot_qty,
                perp_qty=perp_qty,
                spot_pnl=spot_pnl,
                perp_pnl=perp_pnl,
                gross_pnl=gross_pnl,
                total_pnl=total_pnl,
                exit_reason="end_of_series",
                entry_z=entry_z_recorded,
            )
        )
        equity_curve[t] = equity

    return trades, equity, equity_curve
