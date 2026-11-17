"""Order-Imbalance trading strategy (Cartea/Jaimungal/Penalva 2015 Ch. 12).

The order-book imbalance signal ``I_t`` is the normalised bid-vs-ask
volume at the top N levels:

    I_t = (Σ bid_sizes - Σ ask_sizes) / (Σ bid_sizes + Σ ask_sizes)

Bounded ``[-1, +1]``. Positive = aggregate bid-side dominates (buyers
posting more depth); negative = ask-side dominates.

Per Cartea Ch. 12 + Easley/O'Hara 2024 (which confirms this in crypto),
extreme imbalance values are predictive of short-term price direction:
the price tends to move into the side where less liquidity sits, because
incoming market orders consume the thinner side faster.

This implementation has two modes:

* **Threshold (v1, this PR)** — Enter LONG when ``I_t > entry_threshold``,
  SHORT when ``I_t < -entry_threshold``. Exit when ``|I_t| <= exit_threshold``,
  time barrier, or stop-loss. Simple, deterministic, fully testable
  on small sample. The dominant signal in retail-latency scalping.

* **Markov chain (v2 scaffold, not implemented)** — Bin imbalance into K
  states; estimate transition probabilities from training data; trade
  based on conditional probability of next-state being an extreme. The
  Cartea full-precision version. Requires N≥10k LOB snapshots for
  stable probability estimation.

Pure Python; same conventions as `tsmom.py`: frozen dataclasses, no I/O.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class OrderImbalanceParams:
    """User-tunable parameters for the order-imbalance strategy."""

    entry_threshold: float = 0.40
    """Absolute imbalance value to enter. |I_t| > entry_threshold triggers
    a position. Cartea Ch. 12 reports significant predictability for
    |I| > 0.3-0.5 in equity microstructure; we use 0.4 as a middle
    ground for crypto perpetuals (top-5 depth at 1 Hz)."""

    exit_threshold: float = 0.10
    """Exit when |I_t| <= exit_threshold (imbalance has reverted). 0.10
    means "neutral enough" — book is roughly balanced again."""

    max_holding_bars: int = 60
    """Time barrier in 1-second LOB snapshots. 60 = 1 minute max hold.
    Order-imbalance edge decays in seconds; longer holds give back gains
    to noise."""

    stop_loss_pct: float = 0.003
    """Per-position stop loss (30 bps). At very high turnover, even
    individual position losses must be tight or costs eat everything."""

    position_pct: float = 0.02
    """Notional size per trade as fraction of equity. 2% per trade with
    high turnover is the dynamic-bucket equivalent of TSMOM's 50%."""


@dataclass(frozen=True)
class OrderImbalanceTrade:
    """One closed order-imbalance round-trip."""

    side: str  # 'long' or 'short'
    entry_idx: int
    exit_idx: int
    entry_price: float
    exit_price: float
    quantity: float
    pnl: float  # net after slippage + fees
    exit_reason: str  # 'imbalance_reversion' | 'time_barrier' | 'stop_loss' | 'end_of_data'


@dataclass(frozen=True)
class OrderImbalanceBT:
    """One BT run's summary, returned to the engine for persister."""

    trades: list[OrderImbalanceTrade]
    final_equity: float
    max_drawdown_pct: float
    trade_pnls: list[float]
    equity_curve: list[float]
    win_rate: float
    sharpe_ratio: float | None


def _imbalance_from_lob(
    bid_sizes: list[float],
    ask_sizes: list[float],
) -> float:
    """Pure function: order-imbalance from top-N depths each side."""
    bid_sum = sum(bid_sizes)
    ask_sum = sum(ask_sizes)
    total = bid_sum + ask_sum
    if total <= 0:
        return 0.0
    return (bid_sum - ask_sum) / total


def backtest_order_imbalance(
    *,
    snapshots: list[dict],
    params: OrderImbalanceParams,
    initial_capital: float = 100_000.0,
    fee_bps: float = 10.0,
    slippage_bps: float = 5.0,
) -> OrderImbalanceBT:
    """Run a threshold-mode order-imbalance backtest.

    ``snapshots`` is a list of dicts with keys:
        ``ts``, ``mid_price``, ``bid_sizes``, ``ask_sizes``
    The strategy emits a position at the bid/ask consistent with the
    intended direction; fill price is the mid (a conservative approximation
    that ignores half-spread cost — slippage covers it).

    Returns OrderImbalanceBT. Caller wraps it into a
    BacktestSummaryResponse for persistence via the documented persister.
    """
    if len(snapshots) < 10:
        return OrderImbalanceBT(
            trades=[],
            final_equity=initial_capital,
            max_drawdown_pct=0.0,
            trade_pnls=[],
            equity_curve=[initial_capital],
            win_rate=0.0,
            sharpe_ratio=None,
        )

    cost_rate = (fee_bps + slippage_bps) / 10000.0
    equity = initial_capital
    peak = equity
    max_dd = 0.0
    trades: list[OrderImbalanceTrade] = []
    equity_curve = [equity]

    side: int = 0  # 0 flat, 1 long, -1 short
    qty: float = 0.0
    entry_px: float = 0.0
    entry_idx: int = -1

    for t, snap in enumerate(snapshots):
        mid = snap.get("mid_price", 0.0)
        if mid <= 0:
            equity_curve.append(equity)
            continue
        bid_sizes = snap.get("bid_sizes", [])
        ask_sizes = snap.get("ask_sizes", [])
        imb = _imbalance_from_lob(bid_sizes, ask_sizes)

        # Exit logic for any open position
        exit_now = False
        exit_reason = ""
        if side != 0:
            held = t - entry_idx
            if held >= params.max_holding_bars:
                exit_now, exit_reason = True, "time_barrier"
            elif side == 1 and mid <= entry_px * (1 - params.stop_loss_pct):
                exit_now, exit_reason = True, "stop_loss"
                mid = entry_px * (1 - params.stop_loss_pct)
            elif side == -1 and mid >= entry_px * (1 + params.stop_loss_pct):
                exit_now, exit_reason = True, "stop_loss"
                mid = entry_px * (1 + params.stop_loss_pct)
            elif abs(imb) <= params.exit_threshold:
                exit_now, exit_reason = True, "imbalance_reversion"

        if exit_now:
            pnl_gross = qty * (mid - entry_px) if side == 1 else qty * (entry_px - mid)
            costs = (abs(entry_px * qty) + abs(mid * qty)) * cost_rate
            pnl = pnl_gross - costs
            equity += pnl
            trades.append(
                OrderImbalanceTrade(
                    side="long" if side == 1 else "short",
                    entry_idx=entry_idx,
                    exit_idx=t,
                    entry_price=entry_px,
                    exit_price=mid,
                    quantity=qty,
                    pnl=pnl,
                    exit_reason=exit_reason,
                )
            )
            peak = max(peak, equity)
            if peak > 0:
                max_dd = max(max_dd, (peak - equity) / peak * 100.0)
            side = 0
            qty = 0.0
            entry_idx = -1

        # Entry logic (only if flat)
        if side == 0:
            if imb > params.entry_threshold:
                side = 1
                qty = (equity * params.position_pct) / mid
                entry_px = mid
                entry_idx = t
            elif imb < -params.entry_threshold:
                side = -1
                qty = (equity * params.position_pct) / mid
                entry_px = mid
                entry_idx = t

        equity_curve.append(equity)

    # Force close at end
    if side != 0:
        mid = snapshots[-1].get("mid_price", entry_px)
        pnl_gross = qty * (mid - entry_px) if side == 1 else qty * (entry_px - mid)
        costs = (abs(entry_px * qty) + abs(mid * qty)) * cost_rate
        pnl = pnl_gross - costs
        equity += pnl
        trades.append(
            OrderImbalanceTrade(
                side="long" if side == 1 else "short",
                entry_idx=entry_idx,
                exit_idx=len(snapshots) - 1,
                entry_price=entry_px,
                exit_price=mid,
                quantity=qty,
                pnl=pnl,
                exit_reason="end_of_data",
            )
        )
        equity_curve.append(equity)

    # Sharpe on daily-sampled equity if we have enough data (per the
    # 2026-05-15 lesson: never use sqrt(252*24) on per-trade returns).
    sharpe: float | None = None
    if len(trades) >= 2:
        # Group trade PnL by day for daily-sampled returns
        # snapshots[t].ts may be string or datetime; we just bucket by
        # the integer day-index since first snapshot for simplicity.
        first_ts = snapshots[0].get("ts")
        last_ts = snapshots[-1].get("ts")
        days_span = max(
            1.0,
            (
                (last_ts - first_ts).total_seconds() / 86400.0
                if hasattr(last_ts, "_seconds_") or hasattr(last_ts - first_ts, "total_seconds")
                else len(snapshots) / 86400.0  # fallback: 1 snap/sec
            ),
        )
        daily_pnl_buckets: dict[int, float] = {}
        for tr in trades:
            day_idx = int(tr.exit_idx / max(1, len(snapshots) / max(1, days_span)))
            daily_pnl_buckets[day_idx] = daily_pnl_buckets.get(day_idx, 0.0) + tr.pnl
        daily_returns = [v / initial_capital for v in daily_pnl_buckets.values()]
        if len(daily_returns) > 1:
            mu = sum(daily_returns) / len(daily_returns)
            var = sum((x - mu) ** 2 for x in daily_returns) / (len(daily_returns) - 1)
            sd = math.sqrt(var) if var > 0 else 0.0
            sharpe = (mu / sd) * math.sqrt(252.0) if sd > 0 else None

    n_wins = sum(1 for tr in trades if tr.pnl > 0)
    win_rate = n_wins / max(1, len(trades))

    return OrderImbalanceBT(
        trades=trades,
        final_equity=equity,
        max_drawdown_pct=max_dd,
        trade_pnls=[t.pnl for t in trades],
        equity_curve=equity_curve,
        win_rate=win_rate,
        sharpe_ratio=sharpe,
    )
