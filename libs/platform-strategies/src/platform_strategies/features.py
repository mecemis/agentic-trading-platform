"""The per-bar features the strategy evaluators read.

One function for the backtest engine and the paper strategy runner, so a
strategy sees the same inputs in both. The runner passes a window of the most
recent closed bars; ``FEATURE_WINDOW_BARS`` is long enough that the recursive
indicators (EMA, RSI, ATR, MACD) have forgotten their seed, so the window
gives the features the full history would.
"""

from __future__ import annotations

from platform_strategies.indicators import (
    compute_atr,
    compute_bbands,
    compute_ema,
    compute_macd,
    compute_rsi,
    compute_sma,
    compute_volume_sma,
)

#: Closed bars the paper runner reads per decision.
FEATURE_WINDOW_BARS = 500


def compute_features(
    closes: list[float],
    highs: list[float],
    lows: list[float],
    volumes: list[float],
) -> dict[str, float]:
    """Features for the newest bar from the OHLCV history up to and including it."""
    features: dict[str, float] = {"close": closes[-1]}
    optional: dict[str, float | None] = {
        "sma_20": compute_sma(closes, 20),
        "sma_50": compute_sma(closes, 50),
        "ema_12": compute_ema(closes, 12),
        "rsi_14": compute_rsi(closes, 14),
        "atr_14": compute_atr(highs, lows, closes, 14),
    }
    features.update({k: v for k, v in optional.items() if v is not None})

    bbands = compute_bbands(closes, 20, 2.0)
    if bbands is not None:
        features["bb_upper"] = bbands["upper"]
        features["bb_lower"] = bbands["lower"]
        features["bb_pct_b"] = bbands["pct_b"]

    macd = compute_macd(closes, 12, 26, 9)
    if macd is not None:
        features["macd"] = macd["macd"]
        features["macd_signal"] = macd["signal"]
        features["macd_histogram"] = macd["histogram"]

    vol_sma = compute_volume_sma(volumes, 20)
    if vol_sma is not None and vol_sma > 0 and volumes:
        features["volume_ratio"] = volumes[-1] / vol_sma

    return features
