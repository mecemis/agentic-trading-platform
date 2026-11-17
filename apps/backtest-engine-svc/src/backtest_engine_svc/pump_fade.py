"""Pump-fade family — short overextended small-cap pumps, exit via the canonical triple barrier.

Edge (event study 2026-06-14, ``scripts/research/2026-06-14-smallcap-reversal/``): illiquid
small-cap (5-25M avg quote-vol) perps OVERSHOOT on a >20% single-day pump and revert. Short the
close of the day AFTER the pump (D+1), exit via triple barrier (ATR TP/SL + time stop, default
~D+4).

Why this module exists: the NAKED short has crippling variance — forward record n=100 shows
mean +1.65% but std ~25% (t ~0.66), a fat left tail of squeezes (a short that keeps running loses
30-50%). This routes the SAME signal through the platform's REAL exit machinery (``triple_barrier``
— López de Prado §3.4, the exits ``tsmom`` / ``volume_spike_continuation`` / ``liquidation_cascade``
use) so a stop can truncate that tail. Unlike ``liquidation_cascade.py`` (which inlines the barrier
math), this module IMPORTS the canonical functions — the study's whole point is to measure the
signal under the production exit logic, so it must be that exact logic.

Each pump is an INDEPENDENT event (the event study counted overlapping pumps separately), so this
simulates per-event trades rather than a single one-position-at-a-time stream. The small-cap
universe filter is applied either by the caller (feed only 5-25M-vol symbols) or via the optional
``min/max_avg_quote_volume`` band on this module's signal.
"""

from __future__ import annotations

from dataclasses import dataclass

from backtest_engine_svc.triple_barrier import (
    TripleBarrierConfig,
    arm_barriers,
    compute_atr,
    find_exit,
)


@dataclass(frozen=True)
class PumpFadeParams:
    """Tunable parameters. Defaults match the event study (D+1 entry, ~D+4 exit, 1% round-trip)."""

    pump_threshold: float = 0.20
    """Prior-bar single-day return that triggers a short (event study used >20%)."""

    atr_period: int = 14
    take_profit_atr_multiple: float = 2.0
    stop_loss_atr_multiple: float = 1.5
    time_stop_bars: int = 3
    """Time barrier in bars after entry. 3 daily bars: enter D+1 close, exit by D+4 close."""

    cost_roundtrip: float = 0.01
    """Total round-trip cost as a fraction of notional. 1% matches the event study's
    conservative small-cap (spread-dominated) haircut; sweep lower for cost sensitivity."""

    use_barriers: bool = True
    """True = arm ATR triple barriers (the study). False = naked time-only baseline that
    reproduces the +1.65% (n=100) event-study/forward-tracker result for apples-to-apples."""

    min_avg_quote_volume: float | None = None
    max_avg_quote_volume: float | None = None
    """Optional small-cap band on the trailing avg quote-volume (exclusive of the entry bar).
    Leave both None to let the caller pre-filter the universe instead."""

    vol_window_bars: int = 90


@dataclass(frozen=True)
class PumpFadeTrade:
    """One closed pump-fade short. ``ret`` is the per-event return net of round-trip cost."""

    symbol: str | None
    entry_idx: int
    exit_idx: int
    entry_price: float
    exit_price: float
    ret: float
    exit_reason: str  # 'take_profit' | 'stop_loss' | 'time_barrier'
    atr_at_entry: float
    hold_bars: int


def detect_pump_fade_signal(
    *,
    closes: list[float],
    quote_volumes: list[float],
    t: int,
    params: PumpFadeParams,
) -> str | None:
    """Pure signal: return ``'short'`` if the bar BEFORE ``t`` pumped >threshold, else ``None``.

    Detecting on the prior bar and entering at ``close[t]`` gives the event study's 1-day entry
    delay (pump on D, enter D+1) with no look-ahead. The optional volume band gates the entry to
    the small-cap liquidity tier where reversion lives.
    """
    if t < 2:
        return None
    prev = closes[t - 2]
    if prev <= 0:
        return None
    if closes[t - 1] / prev - 1.0 < params.pump_threshold:
        return None
    if params.min_avg_quote_volume is not None or params.max_avg_quote_volume is not None:
        window = quote_volumes[max(0, t - params.vol_window_bars) : t]  # exclusive of entry bar t
        if not window:
            return None
        avg = sum(window) / len(window)
        if params.min_avg_quote_volume is not None and avg < params.min_avg_quote_volume:
            return None
        if params.max_avg_quote_volume is not None and avg >= params.max_avg_quote_volume:
            return None
    return "short"


def simulate_pump_fade(
    *,
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    quote_volumes: list[float],
    params: PumpFadeParams,
    symbol: str | None = None,
) -> list[PumpFadeTrade]:
    """Simulate every pump-fade short over one symbol's OHLCV history.

    For each detected pump, open a short at ``close[t]`` and exit via the canonical triple barrier
    (ATR-scaled TP/SL + time stop) when ``use_barriers``, else at ``close[t + time_stop_bars]``
    (naked baseline). Events may overlap — each is scored independently, matching the event study.
    """
    n = len(closes)
    for name, arr in (("opens", opens), ("highs", highs), ("lows", lows), ("quote_volumes", quote_volumes)):
        if len(arr) != n:
            raise ValueError(f"{name} length {len(arr)} != closes length {n}")

    trades: list[PumpFadeTrade] = []
    for t in range(2, n):
        if t + 1 >= n:
            break  # no future bar to exit into
        if detect_pump_fade_signal(closes=closes, quote_volumes=quote_volumes, t=t, params=params) is None:
            continue
        entry_price = closes[t]
        if entry_price <= 0:
            continue

        if params.use_barriers:
            atr = compute_atr(highs[: t + 1], lows[: t + 1], closes[: t + 1], params.atr_period)
            if atr is None or atr <= 0:
                continue
            config = TripleBarrierConfig(
                atr_period=params.atr_period,
                pt_atr_mult=params.take_profit_atr_multiple,
                sl_atr_mult=params.stop_loss_atr_multiple,
                max_holding_bars=params.time_stop_bars,
            )
            pt_price, sl_price, time_barrier_idx = arm_barriers(
                entry_price=entry_price, atr_at_entry=atr, direction="short", config=config, entry_idx=t
            )
            exit_ = find_exit(
                highs=highs,
                lows=lows,
                closes=closes,
                entry_idx=t,
                direction="short",
                pt_price=pt_price,
                sl_price=sl_price,
                time_barrier_idx=time_barrier_idx,
            )
            if exit_ is None:
                continue
            exit_idx, exit_price, exit_reason, atr_at_entry = (
                exit_.exit_idx,
                exit_.exit_price,
                exit_.exit_reason,
                atr,
            )
        else:
            exit_idx = min(t + params.time_stop_bars, n - 1)
            if exit_idx <= t:
                continue
            exit_price, exit_reason, atr_at_entry = closes[exit_idx], "time_barrier", 0.0

        ret = -(exit_price / entry_price - 1.0) - params.cost_roundtrip  # short, net round-trip cost
        trades.append(
            PumpFadeTrade(
                symbol=symbol,
                entry_idx=t,
                exit_idx=exit_idx,
                entry_price=entry_price,
                exit_price=exit_price,
                ret=ret,
                exit_reason=exit_reason,
                atr_at_entry=atr_at_entry,
                hold_bars=exit_idx - t,
            )
        )
    return trades
