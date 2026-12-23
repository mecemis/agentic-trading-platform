"""One decision per closed bar, by the same evaluator and features as the backtest.

The runner holds at most one position per strategy, like the backtest
(``max_open_positions=1``): a stop or target hit on the bar closes it first; a
close signal closes a matching position; an entry opens one only when flat.
An entry against an open position is ignored, except for tsmom, which exits on
a flip of its signal as its backtest simulator does.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from strategy_runner_svc.decision import Bar, Holding, UnsupportedStrategyError, decide

pytestmark = pytest.mark.unit

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def _bars(closes: list[float], *, last_low: float | None = None, last_high: float | None = None) -> list[Bar]:
    bars = [
        Bar(open_time=T0 + timedelta(hours=i), open=c, high=c + 1, low=c - 1, close=c, volume=1000.0)
        for i, c in enumerate(closes)
    ]
    last = bars[-1]
    return [
        *bars[:-1],
        Bar(
            open_time=last.open_time,
            open=last.open,
            high=last_high if last_high is not None else last.high,
            low=last_low if last_low is not None else last.low,
            close=last.close,
            volume=last.volume,
        ),
    ]


def _decide(family: str, params: dict[str, Any], bars: list[Bar], holding: Holding | None = None) -> Any:
    return decide(family=family, params=params, bars=bars, holding=holding, strategy_id="s-v1", symbol="BTC-USDT")


#: Rising prices: price above SMA50, MACD positive, RSI in range → momentum long.
RISING = [100 + i * 0.5 + (i % 3) * 0.3 for i in range(120)]
TSMOM = {"lookback_bars": 24, "entry_threshold": 0.0, "stop_loss_pct": 0.1}


def test_a_flat_strategy_opens_on_an_entry_signal_with_the_signals_stop_and_target() -> None:
    decision = _decide("momentum", {"rsi_upper": 101.0}, _bars(RISING))
    assert decision.action == "open"
    assert decision.direction == "long"
    assert decision.stop_loss is not None and decision.stop_loss < RISING[-1]
    assert decision.take_profit is not None and decision.take_profit > RISING[-1]


def test_no_signal_holds() -> None:
    flat = [100.0] * 120
    decision = _decide("momentum", {}, _bars(flat))
    assert (decision.action, decision.direction) == ("hold", None)


def test_an_entry_while_already_holding_that_side_holds() -> None:
    decision = _decide("momentum", {"rsi_upper": 101.0}, _bars(RISING), Holding("long", 1.0, None, None))
    assert decision.action == "hold"


def test_a_stop_hit_on_the_bar_closes_before_any_signal() -> None:
    holding = Holding("long", 1.0, stop_loss=150.0, take_profit=None)
    decision = _decide("momentum", {"rsi_upper": 101.0}, _bars(RISING, last_low=149.0), holding)
    assert (decision.action, decision.direction, decision.reason) == ("close", "close_long", "stop_loss")


def test_a_target_hit_closes_a_short() -> None:
    holding = Holding("short", 1.0, stop_loss=None, take_profit=200.0)
    decision = _decide("momentum", {}, _bars(RISING, last_low=199.0), holding)
    assert (decision.action, decision.direction, decision.reason) == ("close", "close_short", "take_profit")


def test_a_close_signal_closes_a_matching_position() -> None:
    # RSI far above a low ceiling → momentum's close_long.
    decision = _decide("momentum", {"rsi_upper": 55.0}, _bars(RISING), Holding("long", 1.0, None, None))
    assert (decision.action, decision.direction) == ("close", "close_long")


def test_a_close_signal_with_nothing_to_close_holds() -> None:
    assert _decide("momentum", {"rsi_upper": 55.0}, _bars(RISING)).action == "hold"


def test_an_opposite_entry_is_ignored_for_most_families() -> None:
    decision = _decide("momentum", {"rsi_upper": 101.0}, _bars(RISING), Holding("short", 1.0, None, None))
    assert decision.action == "hold"


def test_tsmom_reads_its_close_history_and_exits_on_a_flip() -> None:
    assert _decide("tsmom", TSMOM, _bars(RISING)).direction == "long"
    flip = _decide("tsmom", TSMOM, _bars(RISING), Holding("short", 1.0, None, None))
    assert (flip.action, flip.direction, flip.reason) == ("close", "close_short", "signal_flip")


def test_a_family_without_a_per_bar_evaluator_is_unsupported() -> None:
    with pytest.raises(UnsupportedStrategyError):
        _decide("pairs_trading", {}, _bars(RISING))


def test_a_triple_barrier_exit_is_unsupported_rather_than_approximated() -> None:
    with pytest.raises(UnsupportedStrategyError):
        _decide("momentum", {"exit_method": "triple_barrier"}, _bars(RISING))


_RULES = {
    "entry_long": {"mode": "all", "conditions": [{"left": {"indicator": "close"}, "op": ">", "right": {"value": 0}}]},
    "exit_long": {"mode": "any", "conditions": [{"left": {"indicator": "close"}, "op": "<", "right": {"value": 50}}]},
    "stop": {"kind": "pct", "value": 0.05},
}


def _flat_bars(closes: list[float]) -> list[Bar]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return [
        Bar(open_time=start + timedelta(hours=i), open=c, high=c, low=c, close=c, volume=1.0)
        for i, c in enumerate(closes)
    ]


def test_a_rules_strategy_exits_on_its_exit_rule_while_holding() -> None:
    holding = Holding(side="long", quantity=1.0, stop_loss=None, take_profit=None)

    decision = decide(
        family="rules",
        params=_RULES,
        bars=_flat_bars([100.0, 40.0]),
        holding=holding,
        strategy_id="r",
        symbol="BTC-USDT",
    )

    assert (decision.action, decision.direction) == ("close", "close_long")


def test_a_rules_strategy_enters_with_its_own_stop() -> None:
    decision = decide(
        family="rules", params=_RULES, bars=_flat_bars([100.0, 100.0]), holding=None, strategy_id="r", symbol="BTC-USDT"
    )

    assert (decision.action, decision.direction) == ("open", "long")
    assert decision.stop_loss == pytest.approx(95.0)
    assert decision.take_profit is None


def test_the_runner_loads_enough_bars_for_a_long_rule() -> None:
    from strategy_runner_svc.tick import _bars_needed

    long_rule = {
        **_RULES,
        "entry_long": {
            "mode": "all",
            "conditions": [{"left": {"indicator": "close"}, "op": ">", "right": {"indicator": "sma", "period": 500}}],
        },
    }

    assert _bars_needed(long_rule, "rules") == 502  # SMA(500) + the previous bar + one spare
