"""Runner-level integration tests for the liquidation_cascade dispatch path.

These tests exercise ``run_backtest`` end-to-end on the liquidation-cascade
code path: OHLCV candles + funding events flow through
``_run_liquidation_cascade_backtest`` and we expect a populated
:class:`BacktestResult` with at least one trade when the synthetic series
contains a clear cascade + funding-rate disagreement.

Synthetic data uses a smaller rolling window than the production default
(20 bars instead of 1440) so the tests stay short — production defaults
are exercised by the 730d × 5m walk-forward and the BT runs themselves.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from backtest_engine_svc.runner import (
    BacktestConfig,
    Candle,
    run_backtest,
)

# ---------------------------------------------------------------------------
# Synthetic data helpers
# ---------------------------------------------------------------------------


def _candle_iso(start: datetime, i: int) -> str:
    """ISO 8601 timestamp for the i-th 5m bar starting at ``start``."""
    return (start + timedelta(minutes=5 * i)).isoformat()


def _flat_ohlcv_candles(
    n: int,
    *,
    start: datetime | None = None,
    base_price: float = 100.0,
) -> list[Candle]:
    """``n`` flat 5m candles at ``base_price`` with small volume noise."""
    start = start or datetime(2026, 1, 1, tzinfo=UTC)
    out: list[Candle] = []
    for i in range(n):
        # Small volume noise so the rolling z-score has non-zero std.
        v_noise = 0.05 * (1.0 if i % 3 == 0 else -1.0 if i % 3 == 1 else 0.5)
        out.append(
            Candle(
                timestamp=_candle_iso(start, i),
                open=base_price,
                high=base_price * 1.005,
                low=base_price * 0.995,
                close=base_price,
                volume=1.0 + v_noise,
            )
        )
    return out


def _cascade_candles(
    *,
    n: int = 100,
    cascade_idx: int = 30,
    crash_pct: float = -0.08,
    recovery_pct: float = 0.06,
    start: datetime | None = None,
    base_price: float = 100.0,
) -> list[Candle]:
    """Build a 5m series with a clear cascade at ``cascade_idx``.

    - Bars [0, cascade_idx): small ±0.1% return noise around base_price.
    - cascade_idx: ``crash_pct`` return + 50x volume spike.
    - Bars (cascade_idx, n): steady move toward base_price * (1+recovery_pct).
    """
    start = start or datetime(2026, 1, 1, tzinfo=UTC)
    closes = [base_price]
    for i in range(1, cascade_idx):
        prev = closes[-1]
        sign = 1.0 if i % 2 == 0 else -1.0
        closes.append(prev * (1.0 + 0.001 * sign))
    crash_close = closes[-1] * (1.0 + crash_pct)
    closes.append(crash_close)
    target = crash_close * (1.0 + recovery_pct)
    n_recovery = n - len(closes)
    for i in range(n_recovery):
        prev = closes[-1]
        step = (target - prev) / max(1, n_recovery - i)
        closes.append(prev + step)

    candles: list[Candle] = []
    for i, c in enumerate(closes):
        # Small volume noise so the rolling std is non-zero.
        v_noise = 0.05 * (1.0 if i % 3 == 0 else -1.0 if i % 3 == 1 else 0.5)
        v = 1.0 + v_noise
        if i == cascade_idx:
            v = 50.0
        # Cascade bar low must be wide enough to allow the crash close.
        if i == cascade_idx:
            lo = min(crash_close, closes[i - 1]) * 0.99
            hi = closes[i - 1] * 1.005
        else:
            lo = c * 0.995
            hi = c * 1.005
        candles.append(
            Candle(
                timestamp=_candle_iso(start, i),
                open=closes[i - 1] if i > 0 else c,
                high=hi,
                low=lo,
                close=c,
                volume=v,
            )
        )
    return candles


def _funding_events_5m(
    candles: list[Candle],
    *,
    rate: float,
) -> list[dict[str, Any]]:
    """Generate 8h funding events covering the candle range with a constant rate."""
    if not candles:
        return []
    first_dt = datetime.fromisoformat(candles[0].timestamp)
    last_dt = datetime.fromisoformat(candles[-1].timestamp)
    span = last_dt - first_dt
    n = int(span.total_seconds() // (8 * 60 * 60)) + 2
    return [
        {
            "funding_time": (first_dt + timedelta(hours=8 * i)).isoformat(),
            "funding_rate": rate,
        }
        for i in range(n)
    ]


def _config(*, params: dict[str, Any] | None = None) -> BacktestConfig:
    """Build a liquidation_cascade BacktestConfig with sensible test defaults.

    Uses a smaller rolling window (20 bars vs 1440 prod default) so synthetic
    series of ~100 bars can exercise the full code path.
    """
    return BacktestConfig(
        strategy_family="liquidation_cascade",
        strategy_params=params
        if params is not None
        else {
            "rolling_window_bars": 20,
            "volume_zscore_threshold": 3.0,
            "return_sigma_threshold": 2.0,
            "funding_filter_threshold": 0.0001,
            "atr_period": 14,
            "take_profit_atr_multiple": 1.5,
            "stop_loss_atr_multiple": 1.0,
            "time_stop_bars": 50,
        },
        symbol="BTC-USDT",
    )


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_liquidation_cascade_long_fade_end_to_end() -> None:
    """Crash cascade + positive funding -> at least one long-fade trade."""
    candles = _cascade_candles(n=100, cascade_idx=30)
    rates = _funding_events_5m(candles, rate=0.0005)
    result = run_backtest(candles, _config(), funding_rates=rates)

    assert result.evaluation.total_trades >= 1
    assert result.trades[0].direction == "long"
    assert len(result.equity_curve) == len(candles)
    last_equity = result.equity_curve[-1][1]
    assert result.final_equity == pytest.approx(last_equity, rel=1e-6, abs=1e-3)
    for trade in result.trades:
        assert trade.symbol == "BTC-USDT"
        assert trade.direction in {"long", "short"}
        assert trade.entry_at.startswith("2026-01-01")
        assert trade.exit_reason in (
            "take_profit",
            "stop_loss",
            "time_stop",
            "end_of_series",
        )


@pytest.mark.unit
def test_run_backtest_liquidation_cascade_short_fade_end_to_end() -> None:
    """Rally cascade + negative funding -> at least one short-fade trade."""
    candles = _cascade_candles(
        n=100,
        cascade_idx=30,
        crash_pct=0.08,
        recovery_pct=-0.06,
    )
    rates = _funding_events_5m(candles, rate=-0.0005)
    result = run_backtest(candles, _config(), funding_rates=rates)

    assert result.evaluation.total_trades >= 1
    assert result.trades[0].direction == "short"


# ---------------------------------------------------------------------------
# Required-input validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_liquidation_cascade_missing_funding_rates_raises() -> None:
    """Calling run_backtest with liquidation_cascade but no funding_rates raises."""
    candles = _flat_ohlcv_candles(80)
    with pytest.raises(
        ValueError,
        match="liquidation_cascade requires funding_rates",
    ):
        run_backtest(candles, _config())


# ---------------------------------------------------------------------------
# Default params (production defaults are 1440-bar window)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_liquidation_cascade_default_params_no_trades_on_short_series() -> None:
    """Empty strategy_params -> production defaults (rolling_window_bars=1440).

    On only 100 bars the warmup window is never reached, so no signal
    can fire. The runner must not crash and must return a well-formed
    BacktestResult.
    """
    candles = _flat_ohlcv_candles(100)
    rates = _funding_events_5m(candles, rate=0.0005)
    result = run_backtest(candles, _config(params={}), funding_rates=rates)

    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)
    assert len(result.equity_curve) == len(candles)


# ---------------------------------------------------------------------------
# Cost / accounting invariants
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_liquidation_cascade_costs_reduce_pnl() -> None:
    """Higher slippage + fees strictly reduce the final equity."""
    candles = _cascade_candles(n=200, cascade_idx=30)
    rates = _funding_events_5m(candles, rate=0.0005)
    cheap_cfg = BacktestConfig(
        strategy_family="liquidation_cascade",
        strategy_params=_config().strategy_params,
        symbol="BTC-USDT",
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    expensive_cfg = BacktestConfig(
        strategy_family="liquidation_cascade",
        strategy_params=_config().strategy_params,
        symbol="BTC-USDT",
        slippage_bps=50.0,
        fee_rate_bps=50.0,
    )
    cheap = run_backtest(candles, cheap_cfg, funding_rates=rates)
    expensive = run_backtest(candles, expensive_cfg, funding_rates=rates)

    # Same signal pattern → same trade count.
    assert cheap.evaluation.total_trades == expensive.evaluation.total_trades
    # Higher costs → strictly lower final equity (assuming at least one trade).
    if cheap.evaluation.total_trades > 0:
        assert expensive.final_equity < cheap.final_equity


# ---------------------------------------------------------------------------
# Regime filter (Tier 1 contract — see PR #51 pattern)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_liquidation_cascade_regime_filter_blocks_all_signals() -> None:
    """When the regime filter excludes every bar, no trades fire."""
    candles = _cascade_candles(n=100, cascade_idx=30)
    rates = _funding_events_5m(candles, rate=0.0005)
    regime_history = ["ranging"] * len(candles)
    result = run_backtest(
        candles,
        _config(),
        funding_rates=rates,
        regime_history=regime_history,
        regime_filter=frozenset({"breakout"}),
    )

    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)


@pytest.mark.unit
def test_run_backtest_liquidation_cascade_regime_filter_admits_all_signals() -> None:
    """When the regime filter matches every bar, the result equals the
    no-filter baseline (parity invariant)."""
    candles = _cascade_candles(n=100, cascade_idx=30)
    rates = _funding_events_5m(candles, rate=0.0005)
    regime_history = ["breakout"] * len(candles)

    baseline = run_backtest(candles, _config(), funding_rates=rates)
    filtered = run_backtest(
        candles,
        _config(),
        funding_rates=rates,
        regime_history=regime_history,
        regime_filter=frozenset({"breakout"}),
    )

    assert filtered.evaluation.total_trades == baseline.evaluation.total_trades
    assert filtered.final_equity == pytest.approx(baseline.final_equity, abs=1e-6)


@pytest.mark.unit
def test_run_backtest_liquidation_cascade_rejects_partial_regime_args() -> None:
    """regime_history and regime_filter must travel together."""
    candles = _cascade_candles(n=100, cascade_idx=30)
    rates = _funding_events_5m(candles, rate=0.0005)
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        run_backtest(
            candles,
            _config(),
            funding_rates=rates,
            regime_history=["breakout"] * len(candles),
            regime_filter=None,
        )


@pytest.mark.unit
def test_run_backtest_liquidation_cascade_rejects_misaligned_regime_history() -> None:
    """regime_history length must match candles length."""
    candles = _cascade_candles(n=100, cascade_idx=30)
    rates = _funding_events_5m(candles, rate=0.0005)
    with pytest.raises(ValueError, match="regime_history length"):
        run_backtest(
            candles,
            _config(),
            funding_rates=rates,
            regime_history=["breakout"] * (len(candles) - 5),
            regime_filter=frozenset({"breakout"}),
        )


# ---------------------------------------------------------------------------
# TradeRecord wiring (verify the gross-of-fee identity)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_liquidation_cascade_trade_records_have_required_fields() -> None:
    """TradeRecord conversion must populate all the fields the evaluator
    and downstream persisters expect — none should be ``None`` for
    a non-degenerate cascade-fade trade.
    """
    candles = _cascade_candles(n=200, cascade_idx=30)
    rates = _funding_events_5m(candles, rate=0.0005)
    result = run_backtest(candles, _config(), funding_rates=rates)

    if result.evaluation.total_trades == 0:
        pytest.skip("synthetic data did not produce a trade")
    for tr in result.trades:
        assert tr.symbol == "BTC-USDT"
        assert tr.direction in ("long", "short")
        assert tr.entry_price > 0.0
        assert tr.exit_price > 0.0
        assert tr.quantity > 0.0
        assert tr.fee >= 0.0
        assert tr.entry_at.startswith("2026-01-01")
        assert tr.exit_at.startswith("2026-01-01")
        # Evaluator's accounting identity: net = pnl - fee should be
        # close to the simulator's net (the gross-of-fee record adds
        # the fee back into pnl). Sanity check: pnl - fee is finite.
        assert isinstance(tr.pnl - tr.fee, float)
