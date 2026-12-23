"""A ``rules`` strategy decides the same in the backtest and on the paper runner.

One rule set and one candle series: every signal the backtest's evaluator
gives on a bar, with the position it held then, must be the decision the
runner's ``decide()`` reaches on the same bars with the same position.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from backtest_engine_svc import runner as backtest
from platform_strategies.evaluators import EVALUATOR_REGISTRY
from platform_strategies.rules import POSITION_KEY, RulesEvaluator
from strategy_runner_svc.decision import Bar, Holding, decide

pytestmark = pytest.mark.unit

RULES: dict[str, Any] = {
    "entry_long": {
        "mode": "all",
        "conditions": [
            {
                "left": {"indicator": "ema", "period": 5},
                "op": "crosses_above",
                "right": {"indicator": "sma", "period": 20},
            }
        ],
    },
    "entry_short": {
        "mode": "all",
        "conditions": [
            {
                "left": {"indicator": "ema", "period": 5},
                "op": "crosses_below",
                "right": {"indicator": "sma", "period": 20},
            }
        ],
    },
    "exit_long": {
        "mode": "any",
        "conditions": [{"left": {"indicator": "rsi", "period": 7}, "op": ">", "right": {"value": 70}}],
    },
    "exit_short": {
        "mode": "any",
        "conditions": [{"left": {"indicator": "rsi", "period": 7}, "op": "<", "right": {"value": 30}}],
    },
    "stop": {"kind": "atr", "value": 2.0, "period": 14},
    "target": {"kind": "r", "value": 2.0},
}
START = datetime(2026, 1, 1, tzinfo=UTC)


def _series(n: int = 400) -> list[Bar]:
    bars, price = [], 100.0
    for i in range(n):
        price *= 1 + 0.012 * ((((i * 7919) % 23) - 11) / 11) + 0.004 * (1 if (i // 40) % 2 else -1)
        bars.append(
            Bar(
                open_time=START + timedelta(hours=i),
                open=price,
                high=price * 1.01,
                low=price * 0.99,
                close=price,
                volume=10 + i % 5,
            )
        )
    return bars


class _Recording(RulesEvaluator):
    seen: list[tuple[int, str | None, Any]] = []

    def evaluate(self, features: dict[str, float], strategy_params: dict[str, Any]) -> Any:
        signal = super().evaluate(features, strategy_params)
        # One call per bar, in order: the call number is the bar count so far.
        _Recording.seen.append((len(_Recording.seen) + 1, strategy_params.get(POSITION_KEY), signal))
        return signal


def test_backtest_and_runner_signal_alike_bar_for_bar(monkeypatch: pytest.MonkeyPatch) -> None:
    bars = _series()
    _Recording.seen = []
    monkeypatch.setitem(EVALUATOR_REGISTRY, "rules", _Recording)
    candles = [
        backtest.Candle(
            timestamp=b.open_time.isoformat(), open=b.open, high=b.high, low=b.low, close=b.close, volume=b.volume
        )
        for b in bars
    ]
    config = backtest.BacktestConfig(strategy_family="rules", strategy_params=RULES, symbol="BTC-USDT")
    backtest.run_backtest(candles, config)
    monkeypatch.setitem(EVALUATOR_REGISTRY, "rules", RulesEvaluator)

    assert len(_Recording.seen) == len(bars)
    fired = 0
    for _, position, signal in _Recording.seen:
        assert position in (None, "long", "short")
    for n, position, signal in _Recording.seen:
        holding = None if position is None else Holding(side=position, quantity=1.0, stop_loss=None, take_profit=None)
        decision = decide(
            family="rules", params=RULES, bars=bars[:n], holding=holding, strategy_id="r-v1", symbol="BTC-USDT"
        )
        if signal is None:
            assert decision.action == "hold", n
            continue
        fired += 1
        assert decision.direction == signal.direction, n
        if decision.action == "open":
            assert decision.stop_loss == pytest.approx(float(signal.stop_loss)), n
            assert decision.take_profit == pytest.approx(float(signal.take_profit)), n
    assert fired >= 4  # the series is built to cross several times
    directions = {s.direction for _, _, s in _Recording.seen if s is not None}
    assert {"long", "short"} <= directions
    assert directions & {"close_long", "close_short"}, "no exit was exercised"
    assert any(p is not None for _, p, _ in _Recording.seen), "no bar was decided while holding"
