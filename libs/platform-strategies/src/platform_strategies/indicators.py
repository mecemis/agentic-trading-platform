"""Technical indicator calculations using only the standard library.

All functions return ``None`` when there is insufficient data to
produce a meaningful result.  No external numerical libraries are
required -- only :mod:`math`.
"""

from __future__ import annotations

import math


def compute_sma(closes: list[float], period: int) -> float | None:
    """Simple moving average over the last *period* closes."""
    if len(closes) < period or period <= 0:
        return None
    window = closes[-period:]
    return sum(window) / period


def compute_ema(closes: list[float], period: int) -> float | None:
    """Exponential moving average over all closes with the given *period*.

    The first *period* values are seeded with an SMA, then the EMA
    multiplier is applied for each subsequent value.
    """
    if len(closes) < period or period <= 0:
        return None
    multiplier = 2.0 / (period + 1)
    ema = sum(closes[:period]) / period
    for price in closes[period:]:
        ema = (price - ema) * multiplier + ema
    return ema


def compute_rsi(closes: list[float], period: int = 14) -> float | None:
    """Relative Strength Index (0-100).

    Uses the smoothed (Wilder) moving average method.
    """
    if len(closes) < period + 1 or period <= 0:
        return None

    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]

    gains = [max(d, 0.0) for d in deltas[:period]]
    losses = [max(-d, 0.0) for d in deltas[:period]]
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    for delta in deltas[period:]:
        avg_gain = (avg_gain * (period - 1) + max(delta, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-delta, 0.0)) / period

    if avg_loss == 0.0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def compute_atr(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    period: int = 14,
) -> float | None:
    """Average True Range using Wilder smoothing.

    Requires at least *period + 1* bars (the first true range needs
    the previous close).
    """
    n = len(closes)
    if n < period + 1 or len(highs) < n or len(lows) < n or period <= 0:
        return None

    true_ranges: list[float] = []
    for i in range(1, n):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        true_ranges.append(tr)

    if len(true_ranges) < period:
        return None

    atr = sum(true_ranges[:period]) / period
    for tr in true_ranges[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def compute_bbands(
    closes: list[float],
    period: int = 20,
    std_dev: float = 2.0,
) -> dict[str, float] | None:
    """Bollinger Bands.

    Returns a dict with keys ``upper``, ``middle``, ``lower``,
    ``width``, and ``pct_b``.
    """
    if len(closes) < period or period <= 0:
        return None

    window = closes[-period:]
    middle = sum(window) / period
    variance = sum((x - middle) ** 2 for x in window) / period
    sd = math.sqrt(variance)

    upper = middle + std_dev * sd
    lower = middle - std_dev * sd
    width = (upper - lower) / middle if middle != 0.0 else 0.0

    band_range = upper - lower
    pct_b = (closes[-1] - lower) / band_range if band_range != 0.0 else 0.5

    return {
        "upper": upper,
        "middle": middle,
        "lower": lower,
        "width": width,
        "pct_b": pct_b,
    }


def compute_macd(
    closes: list[float],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> dict[str, float] | None:
    """MACD (Moving Average Convergence/Divergence).

    Returns a dict with keys ``macd``, ``signal``, and ``histogram``.
    Requires at least ``slow + signal - 1`` data points.
    """
    required = slow + signal - 1
    if len(closes) < required or fast <= 0 or slow <= 0 or signal <= 0:
        return None

    fast_ema = _ema_series(closes, fast)
    slow_ema = _ema_series(closes, slow)

    if fast_ema is None or slow_ema is None:
        return None

    # Align lengths -- slow_ema is shorter.
    offset = len(fast_ema) - len(slow_ema)
    macd_line = [f - s for f, s in zip(fast_ema[offset:], slow_ema)]

    if len(macd_line) < signal:
        return None

    signal_ema = _ema_from_values(macd_line, signal)
    if signal_ema is None:
        return None

    macd_val = macd_line[-1]
    signal_val = signal_ema
    histogram = macd_val - signal_val

    return {
        "macd": macd_val,
        "signal": signal_val,
        "histogram": histogram,
    }


def compute_volume_sma(volumes: list[float], period: int = 20) -> float | None:
    """Simple moving average of volume."""
    return compute_sma(volumes, period)


def compute_price_change_pct(closes: list[float], period: int = 1) -> float | None:
    """Percentage price change over *period* bars.

    ``(current - previous) / previous * 100``.
    """
    if len(closes) < period + 1 or period <= 0:
        return None
    previous = closes[-(period + 1)]
    if previous == 0.0:
        return None
    return (closes[-1] - previous) / previous * 100.0


# ------------------------------------------------------------------
# Internal helpers
# ------------------------------------------------------------------


def _ema_series(values: list[float], period: int) -> list[float] | None:
    """Return the full EMA series for *values* with the given *period*."""
    if len(values) < period or period <= 0:
        return None
    multiplier = 2.0 / (period + 1)
    ema = sum(values[:period]) / period
    result = [ema]
    for v in values[period:]:
        ema = (v - ema) * multiplier + ema
        result.append(ema)
    return result


def _ema_from_values(values: list[float], period: int) -> float | None:
    """Return the final EMA value for a list of floats."""
    if len(values) < period or period <= 0:
        return None
    multiplier = 2.0 / (period + 1)
    ema = sum(values[:period]) / period
    for v in values[period:]:
        ema = (v - ema) * multiplier + ema
    return ema
