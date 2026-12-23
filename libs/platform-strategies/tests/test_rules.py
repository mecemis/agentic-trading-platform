"""The ``rules`` family: a strategy written as data, from a user's description.

A rule set names indicators from a fixed list, compares them, and says where
the stop and target go. It is validated before it is stored, read back to
the user as plain lines, and evaluated per bar on the bars up to and
including the decision bar only.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from platform_strategies.evaluators import EVALUATOR_REGISTRY
from platform_strategies.families import FAMILY_TEMPLATES, validate_parameters
from platform_strategies.rules import (
    HISTORY_KEY,
    POSITION_KEY,
    RuleSet,
    RulesEvaluator,
    describe,
    max_lookback,
    validate_rules,
)

pytestmark = pytest.mark.unit

RSI_DIP = {
    "entry_long": {
        "mode": "all",
        "conditions": [
            {"left": {"indicator": "rsi", "period": 14}, "op": "<", "right": {"value": 25}},
            {"left": {"indicator": "close"}, "op": ">", "right": {"indicator": "sma", "period": 200}},
        ],
    },
    "exit_long": {
        "mode": "any",
        "conditions": [{"left": {"indicator": "rsi", "period": 14}, "op": ">", "right": {"value": 60}}],
    },
    "stop": {"kind": "pct", "value": 0.03},
    "target": {"kind": "r", "value": 2.0},
}


def _bars(closes: list[float]) -> dict[str, list[float]]:
    return {
        "open": list(closes),
        "high": [c + 1 for c in closes],
        "low": [c - 1 for c in closes],
        "close": list(closes),
        "volume": [10.0] * len(closes),
    }


def _evaluate(rules: dict[str, Any], closes: list[float], position: str | None = None) -> Any:
    params = {**rules, HISTORY_KEY: _bars(closes), POSITION_KEY: position, "strategy_id": "r-v1", "symbol": "BTC-USDT"}
    return RulesEvaluator().evaluate(features={}, strategy_params=params)


def _cross(op: str, level: float) -> dict[str, Any]:
    return {
        "entry_long": {
            "mode": "all",
            "conditions": [{"left": {"indicator": "close"}, "op": op, "right": {"value": level}}],
        },
        "stop": {"kind": "pct", "value": 0.01},
    }


def test_a_valid_rule_set_has_no_problems() -> None:
    assert validate_rules(RSI_DIP) == []


def test_unknown_indicator_and_out_of_range_period_are_reported() -> None:
    bad = {
        **RSI_DIP,
        "entry_long": {
            "mode": "all",
            "conditions": [
                {"left": {"indicator": "stoch", "period": 14}, "op": "<", "right": {"value": 20}},
                {"left": {"indicator": "sma", "period": 1000}, "op": "<", "right": {"indicator": "close"}},
            ],
        },
    }

    problems = validate_rules(bad)

    assert len(problems) == 2, problems
    assert problems[0].startswith("entry_long.conditions.0.left.indicator: ")
    assert "stoch" in problems[0]
    assert problems[1].startswith("entry_long.conditions.1.left.period: ")


def test_a_rule_set_needs_an_entry_and_a_stop() -> None:
    problems = validate_rules({"exit_long": RSI_DIP["exit_long"]})

    assert any(p.startswith("stop: ") for p in problems)
    assert any("entry_long or entry_short" in p for p in problems)


def test_describe_reads_like_the_dashboard_lines() -> None:
    rules = RuleSet.model_validate(RSI_DIP)

    assert describe(rules, "en") == [
        "Long when RSI(14) < 25 and close > SMA(200)",
        "Close long when RSI(14) > 60",
        "Stop: 3% from entry",
        "Target: 2 × the stop distance",
    ]
    assert describe(rules, "tr") == [
        "Long aç: RSI(14) < 25 ve kapanış > SMA(200)",
        "Long kapat: RSI(14) > 60",
        "Zarar durdur: girişten %3",
        "Hedef: zarar durdurma mesafesinin 2 katı",
    ]


def test_max_lookback_is_the_longest_window() -> None:
    rules = RuleSet.model_validate(RSI_DIP)

    assert max_lookback(rules) == 200


def test_rsi_rule_fires_on_the_bar_it_crosses() -> None:
    rules = {
        "entry_long": {
            "mode": "all",
            "conditions": [{"left": {"indicator": "rsi", "period": 3}, "op": "crosses_below", "right": {"value": 30}}],
        },
        "stop": {"kind": "pct", "value": 0.02},
        "target": {"kind": "pct", "value": 0.04},
    }
    rising = [100.0 + i for i in range(15)]  # RSI(3) reads 13 bars

    assert _evaluate(rules, rising) is None
    signal = _evaluate(rules, [*rising, 95.0])

    assert signal.direction == "long"
    assert signal.entry_price == Decimal("95.0")
    assert signal.stop_loss == Decimal("95.0") * Decimal("0.98")
    assert signal.take_profit == Decimal("95.0") * Decimal("1.04")
    # One bar later RSI is still under 30 but no longer crossing.
    assert _evaluate(rules, [*rising, 95.0, 94.0]) is None


def test_crosses_need_a_previous_bar() -> None:
    assert _evaluate(_cross("crosses_above", 100.0), [105.0]) is None
    assert _evaluate(_cross("crosses_above", 100.0), [95.0, 105.0]).direction == "long"


def test_both_sides_firing_is_no_signal() -> None:
    both = {
        "entry_long": {
            "mode": "all",
            "conditions": [{"left": {"indicator": "close"}, "op": ">", "right": {"value": 1}}],
        },
        "entry_short": {
            "mode": "all",
            "conditions": [{"left": {"indicator": "close"}, "op": ">", "right": {"value": 1}}],
        },
        "stop": {"kind": "pct", "value": 0.01},
    }

    assert _evaluate(both, [100.0, 101.0]) is None


def test_a_held_position_only_looks_at_its_exit() -> None:
    rules = {
        **_cross(">", 0.0),
        "exit_long": {
            "mode": "any",
            "conditions": [{"left": {"indicator": "close"}, "op": "<", "right": {"value": 50}}],
        },
    }

    assert _evaluate(rules, [100.0, 40.0], position="long").direction == "close_long"
    assert _evaluate(rules, [100.0, 60.0], position="long") is None
    assert _evaluate(rules, [100.0, 40.0], position=None).direction == "long"


def test_an_atr_stop_and_an_r_target_are_placed_from_the_entry() -> None:
    rules = {
        **_cross(">", 0.0),
        "stop": {"kind": "atr", "value": 2.0, "period": 2},
        "target": {"kind": "r", "value": 1.5},
    }

    signal = _evaluate(rules, [100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0])

    # Every bar ranges 2 (high = close + 1, low = close - 1), so ATR(2) is 2.
    assert signal.stop_loss == Decimal("96.0")
    assert signal.take_profit == Decimal("106.0")


def test_highest_looks_only_at_the_bars_before_this_one() -> None:
    breakout = {
        "entry_long": {
            "mode": "all",
            "conditions": [{"left": {"indicator": "close"}, "op": ">", "right": {"indicator": "highest", "period": 3}}],
        },
        "stop": {"kind": "pct", "value": 0.01},
    }

    # Previous three highs are 101, 102, 103; a close of 105 breaks out.
    assert _evaluate(breakout, [100.0, 101.0, 102.0, 105.0]).direction == "long"
    assert _evaluate(breakout, [100.0, 101.0, 102.0, 102.5]) is None


def test_the_evaluator_uses_no_bar_after_the_decision_bar() -> None:
    closes = [100.0 + (i % 7) - (i % 3) for i in range(260)]
    window = closes[:240]

    before = _evaluate(RSI_DIP, window)
    assert _evaluate(RSI_DIP, list(window)) == before
    # The evaluator only ever sees the history it is handed; handing it the same
    # prefix after the full series was seen changes nothing.
    _evaluate(RSI_DIP, closes)
    assert _evaluate(RSI_DIP, window) == before


def test_the_history_window_beyond_the_lookback_does_not_change_the_signal() -> None:
    rules = {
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
        "stop": {"kind": "pct", "value": 0.01},
    }
    closes = [100.0 + ((i * 37) % 11) - 5 for i in range(400)]
    needed = max_lookback(RuleSet.model_validate(rules)) + 2

    for end in range(needed, len(closes)):
        assert _evaluate(rules, closes[:end]) == _evaluate(rules, closes[end - needed : end]), end


def test_rules_is_registered_and_listed_as_built_from_a_description() -> None:
    assert EVALUATOR_REGISTRY["rules"] is RulesEvaluator
    template = FAMILY_TEMPLATES["rules"]
    assert template.described is True
    assert template.parameters == ()
    assert template.as_dict()["described"] is True
    assert validate_parameters("rules", RSI_DIP) == []
