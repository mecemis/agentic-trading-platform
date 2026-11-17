"""Triple Barrier method — volatility-scaled exits (López de Prado §3.4).

Reference: López de Prado, *Advances in Financial Machine Learning*
(2018), §3.4 "The Triple-Barrier Method".

When a position is opened, three exit barriers are armed:

1. **Profit-take** (horizontal, above entry for longs / below for shorts).
   Width is ``k_pt × ATR / entry_price`` of entry — adapts to volatility.
2. **Stop-loss** (horizontal, mirror image with ``k_sl``).
3. **Time barrier** (vertical) — hard limit at entry_idx + max_holding_bars.

Whichever barrier is hit FIRST determines the exit. This adapts to
volatility regimes: in calm markets, narrow barriers → quick rotations;
in volatile markets, wide barriers → tolerate noise.

Compare with fixed-pct exits used by the existing strategy evaluators:
those use ``stop_loss_pct=2.5%`` regardless of whether ATR is at 0.5%
(too wide) or 5% (too narrow), causing chronic over- or under-stopping.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TripleBarrierConfig:
    """Configuration for the triple-barrier exit method.

    Per López de Prado §3.4, barrier widths scale with the ATR at
    entry rather than a fixed percentage. ``max_holding_bars`` is the
    vertical (time) barrier — a hard upper bound on holding period.
    """

    atr_period: int = 14  # bars for ATR rolling window
    pt_atr_mult: float = 2.0  # profit-take width multiplier
    sl_atr_mult: float = 1.5  # stop-loss width multiplier
    max_holding_bars: int = 48  # time barrier (in bars)


@dataclass(frozen=True)
class TripleBarrierExit:
    """Outcome of the triple-barrier exit search."""

    exit_idx: int  # candle index of exit
    exit_price: float  # price at exit
    exit_reason: str  # 'take_profit' | 'stop_loss' | 'time_barrier'
    pt_price: float  # the armed PT barrier (for diagnostics)
    sl_price: float  # the armed SL barrier
    time_barrier_idx: int  # the armed time barrier index


def compute_atr(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    period: int,
) -> float | None:
    """Average True Range over the ``period`` most recent bars.

    Per López de Prado §3.4 we estimate volatility at entry to size the
    horizontal barriers. We use a simple-mean ATR (vs Wilder smoothing)
    for explainability — this is the same simple-mean form used in the
    triple-barrier reference implementation.

    ``TR_t = max(high_t - low_t, |high_t - close_{t-1}|, |low_t - close_{t-1}|)``.
    For the very first bar in the input series there is no previous close,
    so the true range degenerates to the high-low range.

    Returns ``None`` when fewer than ``period + 1`` bars are available.
    """
    if len(highs) != len(lows) or len(highs) != len(closes):
        raise ValueError("highs/lows/closes must be same length")
    if len(highs) < period + 1:
        return None
    trs: list[float] = []
    for i in range(len(highs) - period, len(highs)):
        if i == 0:
            tr = highs[i] - lows[i]
        else:
            tr = max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
        trs.append(tr)
    return sum(trs) / len(trs)


def arm_barriers(
    *,
    entry_price: float,
    atr_at_entry: float,
    direction: str,
    config: TripleBarrierConfig,
    entry_idx: int,
) -> tuple[float, float, int]:
    """Compute the 3 barriers for a new position.

    Per López de Prado §3.4, barrier widths are expressed as multiples
    of ``ATR / entry_price`` so the absolute width adapts to volatility:
    a 2-ATR profit-take is wide in volatile regimes and narrow in calm
    ones, eliminating the regime-dependence of fixed-percent exits.

    Returns ``(pt_price, sl_price, time_barrier_idx)``.
    """
    if entry_price <= 0:
        raise ValueError(f"entry_price must be > 0, got {entry_price}")
    if atr_at_entry <= 0:
        raise ValueError(f"atr_at_entry must be > 0, got {atr_at_entry}")
    if direction not in ("long", "short"):
        raise ValueError(f"direction must be 'long'|'short', got {direction!r}")

    atr_pct = atr_at_entry / entry_price
    if direction == "long":
        pt_price = entry_price * (1 + config.pt_atr_mult * atr_pct)
        sl_price = entry_price * (1 - config.sl_atr_mult * atr_pct)
    else:
        pt_price = entry_price * (1 - config.pt_atr_mult * atr_pct)
        sl_price = entry_price * (1 + config.sl_atr_mult * atr_pct)

    time_barrier_idx = entry_idx + config.max_holding_bars
    return pt_price, sl_price, time_barrier_idx


def find_exit(
    *,
    highs: list[float],
    lows: list[float],
    closes: list[float],
    entry_idx: int,
    direction: str,
    pt_price: float,
    sl_price: float,
    time_barrier_idx: int,
) -> TripleBarrierExit | None:
    """Walk bars after entry, return first barrier hit.

    Per López de Prado §3.4, whichever of the three barriers (profit-take,
    stop-loss, time) is touched first determines the exit. We assume bar
    granularity (no intra-bar tick data), so when both PT and SL are
    breached on the same bar we take the conservative choice and record
    a stop-loss hit — the worst-case for the strategy. The text of
    §3.4 leaves this as a modeling choice; selecting SL is the standard
    conservative assumption in research codebases.

    For longs: PT hit when ``high >= pt_price``; SL hit when ``low <= sl_price``.
    For shorts the inequalities are mirrored.

    If neither price barrier is hit by ``time_barrier_idx`` (or the end
    of the candle history, whichever is earlier), the exit is the close
    price of that final bar with reason ``'time_barrier'``.

    Returns ``None`` only when ``entry_idx`` is at or past the end of
    the candle history (no future bars to check) — defensive guard.
    """
    if entry_idx + 1 >= len(closes):
        return None  # no future bars to check

    last_idx = min(time_barrier_idx, len(closes) - 1)
    for i in range(entry_idx + 1, last_idx + 1):
        if direction == "long":
            sl_hit = lows[i] <= sl_price
            pt_hit = highs[i] >= pt_price
        else:
            sl_hit = highs[i] >= sl_price
            pt_hit = lows[i] <= pt_price

        if sl_hit and pt_hit:
            # Conservative: assume SL hit first (worst case for the strategy)
            return TripleBarrierExit(
                exit_idx=i,
                exit_price=sl_price,
                exit_reason="stop_loss",
                pt_price=pt_price,
                sl_price=sl_price,
                time_barrier_idx=time_barrier_idx,
            )
        if sl_hit:
            return TripleBarrierExit(
                exit_idx=i,
                exit_price=sl_price,
                exit_reason="stop_loss",
                pt_price=pt_price,
                sl_price=sl_price,
                time_barrier_idx=time_barrier_idx,
            )
        if pt_hit:
            return TripleBarrierExit(
                exit_idx=i,
                exit_price=pt_price,
                exit_reason="take_profit",
                pt_price=pt_price,
                sl_price=sl_price,
                time_barrier_idx=time_barrier_idx,
            )

    # Time barrier hit — exit at the time-barrier candle's close
    return TripleBarrierExit(
        exit_idx=last_idx,
        exit_price=closes[last_idx],
        exit_reason="time_barrier",
        pt_price=pt_price,
        sl_price=sl_price,
        time_barrier_idx=time_barrier_idx,
    )
