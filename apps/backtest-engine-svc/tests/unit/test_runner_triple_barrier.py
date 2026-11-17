"""Runner-level integration tests for the triple-barrier exit method.

Reference: López de Prado, *Advances in Financial Machine Learning*
(2018), §3.4.

These tests exercise the per-symbol path of ``run_backtest`` with
``exit_method='triple_barrier'`` opt-in via ``strategy_params``. We
inject a deterministic stub evaluator into ``EVALUATOR_REGISTRY`` so
that the entry/exit semantics depend only on the runner's barrier
logic and not on the production momentum/breakout heuristics.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from backtest_engine_svc.runner import (
    BacktestConfig,
    Candle,
    run_backtest,
)
from platform_strategies.evaluators import EVALUATOR_REGISTRY, StrategySignal

# ---------------------------------------------------------------------------
# Test infrastructure
# ---------------------------------------------------------------------------


class _OneShotLongEvaluator:
    """Stub evaluator: emits exactly one ``long`` signal at bar ``trigger_idx``.

    We track an internal counter so the runner sees a single entry; the
    triple-barrier exit logic then takes over and decides when (and
    why) to exit. The evaluator emits no SL/TP — the runner must derive
    them from ATR per the triple-barrier method.
    """

    def __init__(self) -> None:
        self._call_count = 0

    def evaluate(
        self,
        features: dict[str, float],
        strategy_params: dict[str, Any],
    ) -> StrategySignal | None:
        trigger_idx = int(strategy_params.get("trigger_idx", 30))
        self._call_count += 1
        # Bar index is (call_count - 1) since runner calls once per bar.
        if self._call_count - 1 != trigger_idx:
            return None
        return StrategySignal(
            strategy_id="test-long",
            strategy_version="1.0.0",
            symbol=strategy_params.get("symbol", ""),
            direction="long",
            confidence=0.9,
            entry_price=Decimal(str(features.get("close", 100.0))),
            stop_loss=None,  # triple-barrier path will override anyway
            take_profit=None,
            rationale="stub long entry",
        )


@pytest.fixture
def stub_evaluator(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Register the stub evaluator under family name ``test_long``."""
    monkeypatch.setitem(EVALUATOR_REGISTRY, "test_long", _OneShotLongEvaluator)
    yield


def _candle(ts: str, close: float, *, high: float | None = None, low: float | None = None) -> Candle:
    h = high if high is not None else close
    lo = low if low is not None else close
    return Candle(timestamp=ts, open=close, high=h, low=lo, close=close, volume=1.0)


def _ts(i: int) -> str:
    return f"2026-01-01T{i // 60:02d}:{i % 60:02d}:00+00:00"


def _flat_candles(n: int, price: float = 100.0) -> list[Candle]:
    """Return ``n`` candles with constant OHLC = ``price`` (for ATR seed)."""
    return [_candle(_ts(i), price) for i in range(n)]


def _config(
    *,
    family: str = "test_long",
    exit_method: str = "triple_barrier",
    trigger_idx: int = 30,
    extra: dict[str, Any] | None = None,
) -> BacktestConfig:
    params: dict[str, Any] = {
        "exit_method": exit_method,
        "atr_period": 14,
        "pt_atr_mult": 2.0,
        "sl_atr_mult": 1.5,
        "max_holding_bars": 5,
        "trigger_idx": trigger_idx,
    }
    if extra:
        params.update(extra)
    return BacktestConfig(
        strategy_family=family,
        strategy_params=params,
        symbol="BTC-USDT",
        initial_capital=100_000.0,
    )


# ---------------------------------------------------------------------------
# Triple-barrier path
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_triple_barrier_long_pt_hit(stub_evaluator: None) -> None:
    """Long entry with rising prices → take_profit barrier triggers exit."""
    # Build 30 flat-ish candles with a 1-unit high-low range so ATR
    # at entry ≈ 1.0 (atr_pct ≈ 0.01, PT mult = 2.0 → +2% ≈ 102.0).
    # Then bars 31..36 ramp up to 105 → PT (~102) hit at bar 31.
    candles: list[Candle] = []
    for i in range(30):
        candles.append(_candle(_ts(i), 100.0, high=100.5, low=99.5))
    # Entry trigger at bar 30 → close = 100.0
    candles.append(_candle(_ts(30), 100.0, high=100.5, low=99.5))
    # Subsequent bars ramp up — high crosses PT
    for i in range(31, 38):
        price = 100.0 + (i - 30) * 1.5
        candles.append(_candle(_ts(i), price, high=price + 0.5, low=price - 0.5))

    result = run_backtest(candles, _config(trigger_idx=30))

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.direction == "long"
    assert trade.exit_reason == "take_profit"
    # Exit price ~ entry * (1 + 2 * atr_pct), which is ~102 — strictly
    # above entry, so PnL is positive.
    assert trade.exit_price > trade.entry_price


@pytest.mark.unit
def test_run_backtest_triple_barrier_long_sl_hit(stub_evaluator: None) -> None:
    """Long entry with crashing prices → stop_loss barrier triggers exit."""
    candles: list[Candle] = []
    for i in range(30):
        candles.append(_candle(_ts(i), 100.0, high=100.5, low=99.5))
    # Entry trigger at bar 30
    candles.append(_candle(_ts(30), 100.0, high=100.5, low=99.5))
    # Subsequent bars crash — low crosses SL (~98.5 with sl_mult=1.5,
    # atr_pct≈0.01, so SL ≈ 100*(1 - 0.015) = 98.5)
    for i in range(31, 38):
        price = 100.0 - (i - 30) * 2.0
        candles.append(_candle(_ts(i), price, high=price + 0.5, low=price - 0.5))

    result = run_backtest(candles, _config(trigger_idx=30))

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.direction == "long"
    assert trade.exit_reason == "stop_loss"
    assert trade.exit_price < trade.entry_price


@pytest.mark.unit
def test_run_backtest_triple_barrier_time_exit(stub_evaluator: None) -> None:
    """Long entry with flat prices for the whole holding window
    → time barrier triggers exit at the bar's close.
    """
    candles: list[Candle] = []
    # 30 priming bars + 1 entry bar + many flat bars after
    for i in range(60):
        candles.append(_candle(_ts(i), 100.0, high=100.5, low=99.5))

    # max_holding_bars=5 → time barrier hits at bar 35 (entry idx 30 + 5)
    result = run_backtest(candles, _config(trigger_idx=30))

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.exit_reason == "time_barrier"
    # Exit AT the bar's close (subject to FillSimulator slippage of
    # a few bps, never the PT or SL barrier price).
    assert trade.exit_price == pytest.approx(100.0, rel=0.01)


@pytest.mark.unit
def test_run_backtest_triple_barrier_skips_entry_when_atr_unavailable(
    stub_evaluator: None,
) -> None:
    """If the candle history is shorter than ``atr_period + 1`` at the
    entry signal, the runner must skip the entry — silently falling
    back to a fixed-pct exit would defeat the purpose of opting in.
    """
    # atr_period=14 → need at least 15 bars of history before entry.
    # Trigger at bar 5 (only 6 bars seen so far) → ATR is None, skip.
    candles = _flat_candles(20)

    result = run_backtest(candles, _config(trigger_idx=5))

    assert len(result.trades) == 0
    # Equity curve still records every bar (mark-to-market unchanged).
    assert len(result.equity_curve) == 20
    assert result.final_equity == pytest.approx(100_000.0)


# ---------------------------------------------------------------------------
# Backwards compatibility: fixed-pct path unchanged
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_default_fixed_pct_unchanged(stub_evaluator: None) -> None:
    """Strategies without ``exit_method`` keep the legacy fixed-pct path.

    Specifically: no ``time_barrier_idx`` is armed, the runner does
    not call ``compute_atr_for_barriers``, and the position closes
    only via SL/TP from the evaluator OR force-close at end-of-run.
    With the stub evaluator emitting None SL/TP and no opt-in, the
    position rides through to end-of-run and closes via ``timeout``.
    """
    candles = _flat_candles(50)

    cfg = BacktestConfig(
        strategy_family="test_long",
        strategy_params={
            # No exit_method -> defaults to fixed_pct
            "trigger_idx": 30,
        },
        symbol="BTC-USDT",
    )
    result = run_backtest(candles, cfg)

    assert len(result.trades) == 1
    trade = result.trades[0]
    # No SL, no TP, no time barrier → force-close at last bar.
    assert trade.exit_reason == "timeout"
