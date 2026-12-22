"""The per-bar features the evaluators read, shared by the backtest and the paper runner.

The paper runner computes them over a window of recent closed bars, not the
whole history a backtest has. The recursive indicators (EMA, RSI, ATR, MACD)
forget their seed geometrically, so over ``FEATURE_WINDOW_BARS`` the window
gives the same features as the full history, and a paper decision matches the
backtest's decision on the same bar.
"""

from __future__ import annotations

import math

import pytest
from platform_strategies.features import FEATURE_WINDOW_BARS, compute_features

pytestmark = pytest.mark.unit


def _series(n: int) -> tuple[list[float], list[float], list[float], list[float]]:
    closes = [100 + 10 * math.sin(i / 7) + i * 0.05 for i in range(n)]
    highs = [c + 1.5 + math.cos(i) for i, c in enumerate(closes)]
    lows = [c - 1.5 - math.sin(i) for i, c in enumerate(closes)]
    volumes = [1000 + 200 * math.sin(i / 3) for i in range(n)]
    return closes, highs, lows, volumes


def test_every_feature_an_evaluator_reads_is_computed_once_there_is_enough_history() -> None:
    closes, highs, lows, volumes = _series(120)
    features = compute_features(closes, highs, lows, volumes)
    assert set(features) == {
        "close", "sma_20", "sma_50", "ema_12", "rsi_14", "atr_14",
        "bb_upper", "bb_lower", "bb_pct_b", "macd", "macd_signal", "macd_histogram", "volume_ratio",
    }  # fmt: skip
    assert features["close"] == closes[-1]


def test_short_history_leaves_the_long_indicators_out() -> None:
    closes, highs, lows, volumes = _series(10)
    assert set(compute_features(closes, highs, lows, volumes)) == {"close"}


def test_the_runners_window_gives_the_same_features_as_the_full_history() -> None:
    closes, highs, lows, volumes = _series(3 * FEATURE_WINDOW_BARS)
    full = compute_features(closes, highs, lows, volumes)
    w = FEATURE_WINDOW_BARS
    windowed = compute_features(closes[-w:], highs[-w:], lows[-w:], volumes[-w:])
    assert windowed.keys() == full.keys()
    for name, value in full.items():
        assert windowed[name] == pytest.approx(value, rel=1e-9, abs=1e-9), name
