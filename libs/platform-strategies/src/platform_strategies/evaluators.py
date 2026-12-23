"""Strategy evaluation logic.

Each evaluator implements deterministic entry/exit condition checks
against a feature dict. Evaluations are fully inspectable -- every
decision includes a human-readable rationale.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol


@dataclass(frozen=True)
class StrategySignal:
    """Output of strategy evaluation."""

    strategy_id: str
    strategy_version: str
    symbol: str
    direction: str  # "long", "short", "close_long", "close_short"
    confidence: float
    entry_price: Decimal | None
    stop_loss: Decimal | None
    take_profit: Decimal | None
    rationale: str


class StrategyEvaluator(Protocol):
    """Protocol for all strategy evaluators."""

    def evaluate(
        self,
        features: dict[str, float],
        strategy_params: dict[str, Any],
    ) -> StrategySignal | None:
        """Evaluate features against strategy conditions.

        Returns a StrategySignal if conditions are met, None otherwise.
        """
        ...


class MomentumEvaluator:
    """Momentum strategy: go long when RSI < 70, price > SMA50, and MACD > 0.

    Parameters (via strategy_params):
        rsi_upper: float = 70.0 -- RSI ceiling for entry
        rsi_lower: float = 30.0 -- RSI floor for exit
        confidence_base: float = 0.6 -- baseline confidence
        atr_multiplier: float = 1.5 -- ATR multiple for stop loss
        reward_risk_ratio: float = 2.0 -- take profit / stop distance
    """

    def evaluate(
        self,
        features: dict[str, float],
        strategy_params: dict[str, Any],
    ) -> StrategySignal | None:
        """Check momentum conditions and return signal if met."""
        rsi = features.get("rsi_14")
        sma_50 = features.get("sma_50")
        macd = features.get("macd")
        macd_histogram = features.get("macd_histogram")
        close = features.get("close")
        atr = features.get("atr_14")

        if rsi is None or sma_50 is None or macd is None or close is None:
            return None

        rsi_upper = strategy_params.get("rsi_upper", 70.0)
        rsi_lower = strategy_params.get("rsi_lower", 30.0)
        confidence_base = strategy_params.get("confidence_base", 0.6)
        atr_multiplier = strategy_params.get("atr_multiplier", 1.5)
        reward_risk_ratio = strategy_params.get("reward_risk_ratio", 2.0)

        # Exit condition: RSI overbought
        if rsi > rsi_upper:
            return StrategySignal(
                strategy_id=strategy_params.get("strategy_id", ""),
                strategy_version=strategy_params.get("strategy_version", "1.0.0"),
                symbol=strategy_params.get("symbol", ""),
                direction="close_long",
                confidence=min(1.0, confidence_base + (rsi - rsi_upper) / 100),
                entry_price=None,
                stop_loss=None,
                take_profit=None,
                rationale=(f"RSI overbought at {rsi:.1f} (threshold {rsi_upper}), closing long position"),
            )

        # Entry condition: RSI < upper, price > SMA50, MACD > 0
        price_above_sma = close > sma_50
        macd_positive = macd > 0
        rsi_in_range = rsi < rsi_upper

        if not (price_above_sma and macd_positive and rsi_in_range):
            return None

        # Compute confidence based on alignment strength
        confidence = confidence_base
        if macd_histogram is not None and macd_histogram > 0:
            confidence += 0.1  # MACD histogram expanding
        if rsi < 50:
            confidence += 0.1  # Room to run
        confidence = min(1.0, confidence)

        entry = Decimal(str(close))
        stop_distance = Decimal(str(atr * atr_multiplier)) if atr else entry * Decimal("0.02")
        stop = entry - stop_distance
        take = entry + stop_distance * Decimal(str(reward_risk_ratio))

        reasons = [
            f"price={close:.2f} > SMA50={sma_50:.2f}",
            f"MACD={macd:.4f} > 0",
            f"RSI={rsi:.1f} < {rsi_upper}",
        ]
        if macd_histogram is not None:
            reasons.append(f"histogram={macd_histogram:.4f}")

        return StrategySignal(
            strategy_id=strategy_params.get("strategy_id", ""),
            strategy_version=strategy_params.get("strategy_version", "1.0.0"),
            symbol=strategy_params.get("symbol", ""),
            direction="long",
            confidence=confidence,
            entry_price=entry,
            stop_loss=stop,
            take_profit=take,
            rationale=f"Momentum long: {', '.join(reasons)}",
        )


class MeanReversionEvaluator:
    """Mean reversion: long when price < BB lower, short when price > BB upper.

    Parameters (via strategy_params):
        bb_pct_b_lower: float = 0.0 -- %B threshold for long entry
        bb_pct_b_upper: float = 1.0 -- %B threshold for short entry
        rsi_oversold: float = 30.0 -- RSI confirmation for long
        rsi_overbought: float = 70.0 -- RSI confirmation for short
        confidence_base: float = 0.5 -- baseline confidence
    """

    def evaluate(
        self,
        features: dict[str, float],
        strategy_params: dict[str, Any],
    ) -> StrategySignal | None:
        """Check mean reversion conditions and return signal if met."""
        close = features.get("close")
        bb_upper = features.get("bb_upper")
        bb_lower = features.get("bb_lower")
        bb_pct_b = features.get("bb_pct_b")
        rsi = features.get("rsi_14")
        sma_20 = features.get("sma_20")

        if close is None or bb_upper is None or bb_lower is None:
            return None

        bb_pct_b_lower = strategy_params.get("bb_pct_b_lower", 0.0)
        bb_pct_b_upper = strategy_params.get("bb_pct_b_upper", 1.0)
        rsi_oversold = strategy_params.get("rsi_oversold", 30.0)
        rsi_overbought = strategy_params.get("rsi_overbought", 70.0)
        confidence_base = strategy_params.get("confidence_base", 0.5)

        effective_pct_b = bb_pct_b if bb_pct_b is not None else _compute_pct_b(close, bb_lower, bb_upper)

        # Long entry: price below lower band
        if effective_pct_b is not None and effective_pct_b <= bb_pct_b_lower:
            confidence = confidence_base
            if rsi is not None and rsi <= rsi_oversold:
                confidence += 0.2  # RSI confirmation
            confidence = min(1.0, confidence)

            entry = Decimal(str(close))
            target = Decimal(str(sma_20)) if sma_20 else entry * Decimal("1.02")
            stop = entry - (target - entry)

            reasons = [f"price={close:.2f} below BB lower={bb_lower:.2f}"]
            if rsi is not None:
                reasons.append(f"RSI={rsi:.1f}")

            return StrategySignal(
                strategy_id=strategy_params.get("strategy_id", ""),
                strategy_version=strategy_params.get("strategy_version", "1.0.0"),
                symbol=strategy_params.get("symbol", ""),
                direction="long",
                confidence=confidence,
                entry_price=entry,
                stop_loss=stop,
                take_profit=target,
                rationale=f"Mean reversion long: {', '.join(reasons)}",
            )

        # Short entry: price above upper band
        if effective_pct_b is not None and effective_pct_b >= bb_pct_b_upper:
            confidence = confidence_base
            if rsi is not None and rsi >= rsi_overbought:
                confidence += 0.2  # RSI confirmation
            confidence = min(1.0, confidence)

            entry = Decimal(str(close))
            target = Decimal(str(sma_20)) if sma_20 else entry * Decimal("0.98")
            stop = entry + (entry - target)

            reasons = [f"price={close:.2f} above BB upper={bb_upper:.2f}"]
            if rsi is not None:
                reasons.append(f"RSI={rsi:.1f}")

            return StrategySignal(
                strategy_id=strategy_params.get("strategy_id", ""),
                strategy_version=strategy_params.get("strategy_version", "1.0.0"),
                symbol=strategy_params.get("symbol", ""),
                direction="short",
                confidence=confidence,
                entry_price=entry,
                stop_loss=stop,
                take_profit=target,
                rationale=f"Mean reversion short: {', '.join(reasons)}",
            )

        return None


class BreakoutEvaluator:
    """Breakout: long when price breaks above BB upper with high volume.

    Parameters (via strategy_params):
        volume_ratio_threshold: float = 1.5 -- min volume ratio for confirmation
        bb_pct_b_threshold: float = 1.0 -- %B above which breakout is detected
        confidence_base: float = 0.55 -- baseline confidence
        atr_multiplier: float = 2.0 -- ATR multiple for stop
        reward_risk_ratio: float = 2.0 -- TP / SL distance ratio
    """

    def evaluate(
        self,
        features: dict[str, float],
        strategy_params: dict[str, Any],
    ) -> StrategySignal | None:
        """Check breakout conditions and return signal if met."""
        close = features.get("close")
        bb_upper = features.get("bb_upper")
        bb_pct_b = features.get("bb_pct_b")
        volume_ratio = features.get("volume_ratio")
        atr = features.get("atr_14")
        macd_histogram = features.get("macd_histogram")

        if close is None or bb_upper is None:
            return None

        volume_ratio_threshold = strategy_params.get("volume_ratio_threshold", 1.5)
        bb_pct_b_threshold = strategy_params.get("bb_pct_b_threshold", 1.0)
        confidence_base = strategy_params.get("confidence_base", 0.55)
        atr_multiplier = strategy_params.get("atr_multiplier", 2.0)
        reward_risk_ratio = strategy_params.get("reward_risk_ratio", 2.0)

        # Need price above upper band
        price_breaking_out = close > bb_upper
        if bb_pct_b is not None:
            price_breaking_out = bb_pct_b >= bb_pct_b_threshold

        # Need elevated volume
        volume_elevated = volume_ratio is not None and volume_ratio >= volume_ratio_threshold

        if not (price_breaking_out and volume_elevated):
            return None

        confidence = confidence_base
        if volume_ratio is not None and volume_ratio > 2.0:
            confidence += 0.1  # Strong volume
        if macd_histogram is not None and macd_histogram > 0:
            confidence += 0.1  # MACD momentum confirmation
        confidence = min(1.0, confidence)

        entry = Decimal(str(close))
        stop_distance = Decimal(str(atr * atr_multiplier)) if atr else entry * Decimal("0.03")
        stop = entry - stop_distance
        take = entry + stop_distance * Decimal(str(reward_risk_ratio))

        reasons = [f"price={close:.2f} > BB upper={bb_upper:.2f}"]
        if volume_ratio is not None:
            reasons.append(f"volume_ratio={volume_ratio:.2f}x")
        if macd_histogram is not None:
            reasons.append(f"MACD histogram={macd_histogram:.4f}")

        return StrategySignal(
            strategy_id=strategy_params.get("strategy_id", ""),
            strategy_version=strategy_params.get("strategy_version", "1.0.0"),
            symbol=strategy_params.get("symbol", ""),
            direction="long",
            confidence=confidence,
            entry_price=entry,
            stop_loss=stop,
            take_profit=take,
            rationale=f"Breakout long: {', '.join(reasons)}",
        )


def _compute_pct_b(close: float, lower: float, upper: float) -> float | None:
    """Compute Bollinger Bands %B from raw values."""
    band_width = upper - lower
    if band_width <= 0:
        return None
    return (close - lower) / band_width


class TsmomEvaluator:
    """Time-series momentum: long when N-bar return > threshold, short
    when < -threshold. Position size scaled by realised volatility.

    Reference: Moskowitz/Ooi/Pedersen 2012; Chan §6 ("Trading on Trend
    Following"). Same algorithm as ``backtest_engine_svc.tsmom`` but
    adapted for the live event-driven context — we get one decision
    per features.computed tick, the throttle handles signal-stable
    re-emission.

    Inputs (via strategy_params injected by the service):
        _close_history: list[float] — chronological closes for the
            symbol, oldest first. Service queries
            ``market_data.candles`` and injects last 200 1h closes.

    Parameters (via strategy_params):
        lookback_bars: int = 168 — past-return window
        entry_threshold: float = 0.0 — |return| threshold to fire
        confidence_base: float = 0.6 — baseline confidence
        stop_loss_pct: float = 0.10 — wide SL; TSMOM exits on signal
            flip rather than price stop, so SL is a safety net only

    The vol-scaling that the backtest simulator applies is NOT
    replicated here — position sizing is delegated to
    position sizing in the live path. We only emit
    direction/confidence; sizing happens downstream.
    """

    def evaluate(
        self,
        features: dict[str, float],
        strategy_params: dict[str, Any],
    ) -> StrategySignal | None:
        """Compute TSMOM signal from injected close history."""
        history = strategy_params.get("_close_history")
        if not history or not isinstance(history, list):
            return None

        lookback_bars = int(strategy_params.get("lookback_bars", 168))
        entry_threshold = float(strategy_params.get("entry_threshold", 0.0))
        confidence_base = float(strategy_params.get("confidence_base", 0.6))
        stop_loss_pct = float(strategy_params.get("stop_loss_pct", 0.10))

        # Need at least lookback_bars + 1 closes (current + N priors)
        if len(history) < lookback_bars + 1:
            return None

        latest_close = float(history[-1])
        prior_close = float(history[-1 - lookback_bars])
        if prior_close <= 0 or latest_close <= 0:
            return None

        past_return = (latest_close / prior_close) - 1.0

        # Outside threshold band: no entry. Avoid noise trades around
        # zero — the backtest simulator skips these too.
        if abs(past_return) <= entry_threshold:
            return None

        # Confidence scales with absolute return magnitude relative to
        # threshold. Capped at +0.3 over base.
        if entry_threshold > 0:
            scale = (abs(past_return) - entry_threshold) / entry_threshold
            confidence = min(1.0, confidence_base + min(0.3, scale * 0.1))
        else:
            confidence = confidence_base

        # Reference price for SL. Prefer features.close (most current
        # tick), fall back to last historical close.
        ref_price = features.get("close", latest_close)
        if ref_price is None or ref_price <= 0:
            return None
        ref = Decimal(str(ref_price))
        sl_distance = ref * Decimal(str(stop_loss_pct))

        common = {
            "strategy_id": strategy_params.get("strategy_id", ""),
            "strategy_version": strategy_params.get("strategy_version", "1.0.0"),
            "symbol": strategy_params.get("symbol", ""),
            "confidence": confidence,
            "entry_price": ref,
        }

        if past_return > 0:
            return StrategySignal(
                **common,
                direction="long",
                stop_loss=ref - sl_distance,
                take_profit=None,  # TSMOM exits on signal flip, not price target
                rationale=(f"tsmom long: {lookback_bars}-bar return={past_return:.4f} > threshold={entry_threshold}"),
            )
        # past_return < 0 (guaranteed by abs() check above)
        return StrategySignal(
            **common,
            direction="short",
            stop_loss=ref + sl_distance,
            take_profit=None,
            rationale=(f"tsmom short: {lookback_bars}-bar return={past_return:.4f} < -threshold={-entry_threshold}"),
        )


#: Families a backtest or paper-runner can dispatch per bar. Textbook
#: strategies only — see each class docstring for the reference.
EVALUATOR_REGISTRY: dict[str, type] = {
    "momentum": MomentumEvaluator,
    "mean_reversion": MeanReversionEvaluator,
    "breakout": BreakoutEvaluator,
    "trend_following": MomentumEvaluator,
    "tsmom": TsmomEvaluator,
}


def _register_rules() -> None:
    from platform_strategies.rules import RulesEvaluator

    EVALUATOR_REGISTRY["rules"] = RulesEvaluator


_register_rules()
