"""One decision per closed bar, by the evaluator and features the backtest uses.

Pure: bars and the current holding in, a decision out. The order follows the
backtest's close-execution path with one position at most:

1. A stop or target hit on the bar closes the position (risk exits first).
2. Otherwise the evaluator runs on the features of the bars so far.
3. A close signal closes a matching position; an entry opens one only when
   flat. An entry against an open position is ignored, except for tsmom,
   which exits when its signal flips, as its backtest simulator does.

After a risk exit the runner does not also enter on the same bar: the close
is an intent still to be filled, so the next bar decides from the new state.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from platform_strategies.evaluators import EVALUATOR_REGISTRY
from platform_strategies.features import compute_features
from platform_strategies.rules import rules_inputs

Action = Literal["open", "close", "hold"]

RULES_FAMILY = "rules"
#: Families whose position ends when the signal turns to the other side.
_FLIP_FAMILIES = frozenset({"tsmom"})
#: Exit methods the runner reproduces; others are refused, not approximated.
_SUPPORTED_EXITS = frozenset({"fixed_pct"})


class UnsupportedStrategyError(ValueError):
    """The runner cannot run this strategy the way its backtest did."""


@dataclass(frozen=True)
class Bar:
    """One closed OHLCV bar."""

    open_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class Holding:
    """The strategy's open paper position and the barriers set when it opened."""

    side: str  # "long" or "short"
    quantity: float
    stop_loss: float | None
    take_profit: float | None


@dataclass(frozen=True)
class Decision:
    action: Action
    direction: str | None  # long, short, close_long, close_short
    reason: str
    stop_loss: float | None = None
    take_profit: float | None = None


def _hold(reason: str) -> Decision:
    return Decision(action="hold", direction=None, reason=reason)


def _close(side: str, reason: str) -> Decision:
    return Decision(action="close", direction=f"close_{side}", reason=reason)


def _barrier_exit(bar: Bar, holding: Holding) -> Decision | None:
    """A stop or target the bar's range reached, stop first as in the backtest."""
    if holding.side == "long":
        if holding.stop_loss is not None and bar.low <= holding.stop_loss:
            return _close("long", "stop_loss")
        if holding.take_profit is not None and bar.high >= holding.take_profit:
            return _close("long", "take_profit")
    if holding.side == "short":
        if holding.stop_loss is not None and bar.high >= holding.stop_loss:
            return _close("short", "stop_loss")
        if holding.take_profit is not None and bar.low <= holding.take_profit:
            return _close("short", "take_profit")
    return None


def _series(bars: list[Bar]) -> dict[str, list[float]]:
    return {
        "open": [b.open for b in bars],
        "high": [b.high for b in bars],
        "low": [b.low for b in bars],
        "close": [b.close for b in bars],
        "volume": [b.volume for b in bars],
    }


def check_supported(family: str, params: dict[str, Any]) -> None:
    """Raise if the runner cannot run this strategy as its backtest does."""
    if family not in EVALUATOR_REGISTRY:
        raise UnsupportedStrategyError(f"family {family!r} has no per-bar evaluator")
    exit_method = params.get("exit_method", "fixed_pct")
    if exit_method not in _SUPPORTED_EXITS:
        raise UnsupportedStrategyError(f"exit method {exit_method!r} is not run on paper")


def decide(
    *,
    family: str,
    params: dict[str, Any],
    bars: list[Bar],
    holding: Holding | None,
    strategy_id: str,
    symbol: str,
    entries: bool = True,
) -> Decision:
    """The decision for the newest bar in ``bars`` (oldest first).

    With ``entries`` off (a paused strategy) the exits still run and an entry
    signal holds.
    """
    check_supported(family, params)
    if not bars:
        return _hold("no closed bars")
    if holding is not None:
        exit_decision = _barrier_exit(bars[-1], holding)
        if exit_decision is not None:
            return exit_decision

    closes = [b.close for b in bars]
    features = compute_features(closes, [b.high for b in bars], [b.low for b in bars], [b.volume for b in bars])
    extra: dict[str, Any] = {"_close_history": closes}
    if family == RULES_FAMILY:
        extra = rules_inputs(params, _series(bars), holding.side if holding is not None else None)
    signal = EVALUATOR_REGISTRY[family]().evaluate(
        features=features,
        strategy_params={**params, "strategy_id": strategy_id, "symbol": symbol, **extra},
    )
    if signal is None:
        return _hold("no signal")
    if signal.direction in ("close_long", "close_short"):
        side = signal.direction.removeprefix("close_")
        if holding is not None and holding.side == side:
            return _close(side, "signal")
        return _hold(f"{signal.direction} signal with nothing to close")
    if holding is None:
        if not entries:
            return _hold(f"{signal.direction} signal while entries are off")
        return Decision(
            action="open",
            direction=signal.direction,
            reason=signal.rationale,
            stop_loss=float(signal.stop_loss) if signal.stop_loss is not None else None,
            take_profit=float(signal.take_profit) if signal.take_profit is not None else None,
        )
    if holding.side != signal.direction and family in _FLIP_FAMILIES:
        return _close(holding.side, "signal_flip")
    return _hold(f"{signal.direction} signal while holding {holding.side}")
