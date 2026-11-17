"""Runner-level tests for the generic-evaluator regime filter
(Tier 1 — PR #53).

These tests cover the per-bar dispatch path in ``run_backtest`` that
serves families registered in ``EVALUATOR_REGISTRY`` (breakout,
momentum, mean_reversion, trend_following). The dedicated simulators
(funding_arb, tsmom, pairs_trading) are tested in their own files.

The semantic under test: regime gating suppresses signal-driven
entries / closes on non-matching bars but does NOT gate risk-driven
exits (SL / TP / time-barrier) — those run unconditionally because
regime is a strategy-logic constraint, not a risk constraint.

We use a deterministic stub evaluator (``_CloseTriggeredLongEvaluator``)
following the pattern in test_runner_triple_barrier.py so the test
outcomes depend only on the runner's regime + risk logic, not on
production momentum / breakout heuristics.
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


_TRIGGER_CLOSE = 130.0
"""Sentinel close price that fires the stub's lone entry signal.

We identify the trigger bar by close price (not call count) so the
test's assertion is robust to the regime gate skipping the evaluator
call: a skipped call doesn't advance any counter, and the trigger
fires iff and only if the runner actually invoked the evaluator on
the bar whose close is ``_TRIGGER_CLOSE``.
"""


class _CloseTriggeredLongEvaluator:
    """Stub: emits one ``long`` signal when ``close == _TRIGGER_CLOSE``.

    Constructed so the runner's regime gate is the only thing that
    can prevent the entry — once an entry has fired, the stub returns
    ``None`` for all subsequent calls.
    """

    def __init__(self) -> None:
        self._fired = False

    def evaluate(
        self,
        features: dict[str, float],
        strategy_params: dict[str, Any],
    ) -> StrategySignal | None:
        if self._fired:
            return None
        if abs(float(features.get("close", 0.0)) - _TRIGGER_CLOSE) > 1e-9:
            return None
        self._fired = True
        return StrategySignal(
            strategy_id="test-long",
            strategy_version="1.0.0",
            symbol=strategy_params.get("symbol", ""),
            direction="long",
            confidence=0.9,
            entry_price=Decimal(str(features.get("close", _TRIGGER_CLOSE))),
            stop_loss=None,
            take_profit=None,
            rationale="stub long entry",
        )


@pytest.fixture
def stub_evaluator(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Register the stub evaluator under family name ``test_long``."""
    monkeypatch.setitem(EVALUATOR_REGISTRY, "test_long", _CloseTriggeredLongEvaluator)
    yield


def _ts(i: int) -> str:
    return f"2026-01-01T{i // 60:02d}:{i % 60:02d}:00+00:00"


def _candle(ts: str, close: float, *, high: float | None = None, low: float | None = None) -> Candle:
    h = high if high is not None else close
    lo = low if low is not None else close
    return Candle(timestamp=ts, open=close, high=h, low=lo, close=close, volume=1.0)


def _candles_with_trigger_at(n: int, trigger_idx: int) -> list[Candle]:
    """``n`` candles where exactly bar ``trigger_idx`` has close
    == _TRIGGER_CLOSE; all others have close == 100.0.

    The stub evaluator's signal-firing condition is "close == trigger
    sentinel," so this lets the test control exactly which bar the
    stub would fire on (absent a regime gate)."""
    out: list[Candle] = []
    for i in range(n):
        close = _TRIGGER_CLOSE if i == trigger_idx else 100.0
        out.append(_candle(_ts(i), close, high=close + 0.5, low=close - 0.5))
    return out


def _config() -> BacktestConfig:
    """Generic-dispatch config (no triple-barrier) so SL/TP come from
    the evaluator's signal — the stub emits ``stop_loss=None`` so we
    isolate the regime gate without ATR-derived risk barriers.

    Slippage and fees are zero so the FillSimulator's beta-distributed
    slippage RNG (which is not seeded) doesn't introduce nondeterminism
    between baseline and filtered runs in the parity test.
    """
    return BacktestConfig(
        strategy_family="test_long",
        strategy_params={},
        symbol="BTC-USDT",
        initial_capital=100_000.0,
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_generic_dispatch_rejects_partial_regime_args(stub_evaluator: None) -> None:
    """regime_filter and regime_history must travel together."""
    candles = _candles_with_trigger_at(50, trigger_idx=30)
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        run_backtest(
            candles,
            _config(),
            regime_history=["trending_up"] * len(candles),
            regime_filter=None,
        )
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        run_backtest(
            candles,
            _config(),
            regime_history=None,
            regime_filter=frozenset({"trending_up"}),
        )


@pytest.mark.unit
def test_generic_dispatch_rejects_misaligned_regime_history(stub_evaluator: None) -> None:
    """regime_history length must equal candles length."""
    candles = _candles_with_trigger_at(50, trigger_idx=30)
    with pytest.raises(ValueError, match="regime_history length"):
        run_backtest(
            candles,
            _config(),
            regime_history=["trending_up"] * (len(candles) - 5),
            regime_filter=frozenset({"trending_up"}),
        )


# ---------------------------------------------------------------------------
# Parity invariant
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_generic_dispatch_admit_all_matches_baseline(stub_evaluator: None) -> None:
    """A filter that admits every bar reproduces the no-filter baseline.

    Both runs should fire exactly one entry at the trigger bar and
    produce the same final-equity (the trade is force-closed at
    end-of-data via the ``timeout`` exit reason because the stub emits
    no SL/TP and no close signal).
    """
    candles = _candles_with_trigger_at(40, trigger_idx=30)
    regime_history = ["trending_up"] * len(candles)

    baseline = run_backtest(candles, _config())
    filtered = run_backtest(
        candles,
        _config(),
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert len(filtered.trades) == 1
    assert len(baseline.trades) == 1
    assert filtered.evaluation.total_trades == baseline.evaluation.total_trades
    assert filtered.final_equity == pytest.approx(baseline.final_equity, abs=1e-6)
    assert len(filtered.equity_curve) == len(baseline.equity_curve)


# ---------------------------------------------------------------------------
# Suppression
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_generic_dispatch_block_at_entry_bar_suppresses_entry(stub_evaluator: None) -> None:
    """If the regime filter excludes the bar where the trigger fires,
    the entry never fires and no trades happen.

    This is the load-bearing assertion: the regime gate must run BEFORE
    the evaluator dispatch so the trigger close (= ``_TRIGGER_CLOSE``)
    is never seen by the evaluator. If the gate ran AFTER the
    evaluator returned a signal, the signal would still open a
    position.
    """
    candles = _candles_with_trigger_at(40, trigger_idx=30)
    # range_bound at the trigger bar, trending_up everywhere else.
    regime_history = ["trending_up"] * len(candles)
    regime_history[30] = "range_bound"

    result = run_backtest(
        candles,
        _config(),
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert result.trades == []
    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)


@pytest.mark.unit
def test_generic_dispatch_block_all_bars_yields_no_trades(stub_evaluator: None) -> None:
    """A filter set that excludes every bar produces zero trades."""
    candles = _candles_with_trigger_at(40, trigger_idx=30)
    regime_history = ["range_bound"] * len(candles)

    result = run_backtest(
        candles,
        _config(),
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert result.trades == []
    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)
    # Equity curve still has length-equal MTM marks.
    assert len(result.equity_curve) == len(candles)
