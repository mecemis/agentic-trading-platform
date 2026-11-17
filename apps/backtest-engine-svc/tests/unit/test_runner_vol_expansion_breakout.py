"""Runner-level integration tests for the vol_expansion_breakout dispatch path.

Exercises ``run_backtest`` end-to-end on the volume-expansion-breakout
path: candles flow through ``_run_vol_expansion_breakout_backtest`` and
we expect a populated :class:`BacktestResult` with at least one trade
when the synthetic series contains a clear compression-then-expansion
pattern.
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
    """ISO 8601 timestamp for the i-th 1h bar starting at ``start``."""
    return (start + timedelta(hours=i)).isoformat()


def _candle(ts: str, close: float, volume: float) -> Candle:
    return Candle(
        timestamp=ts,
        open=close,
        high=close * 1.001,
        low=close * 0.999,
        close=close,
        volume=volume,
    )


def _compress_expand_candles(
    *,
    n: int = 80,
    compress_start: int = 5,
    compress_len: int = 30,
    fire_idx: int = 35,
    base_price: float = 100.0,
    spike_pct: float = 0.10,
    revert: bool = False,
    start: datetime | None = None,
) -> list[Candle]:
    """Build a 1h series with a compress→expand→breakout pattern.

    - Bars [0, compress_start): baseline price + baseline volume.
    - Bars [compress_start, compress_start+compress_len): low volume (10),
      flat price.
    - fire_idx: high volume (1000), price jumps to base × (1+spike_pct).
    - Bars (fire_idx, n): if revert=False, prices stay near spike level
      (so per-leg stop doesn't trigger). If revert=True, prices fall back.

    Defaults sized so vol_pct_lookback=30 has sufficient warmup at fire_idx=35.
    """
    start = start or datetime(2026, 1, 1, tzinfo=UTC)
    closes = [base_price] * n
    volumes = [100.0 + 0.1 * (1.0 if i % 3 == 0 else -1.0 if i % 3 == 1 else 0.0) for i in range(n)]
    for i in range(compress_start, min(compress_start + compress_len, n)):
        volumes[i] = 10.0
    volumes[fire_idx] = 1000.0
    spike_price = base_price * (1.0 + spike_pct)
    closes[fire_idx] = spike_price
    if revert:
        for j in range(fire_idx + 1, n):
            decay = 1.0 - 0.01 * (j - fire_idx)
            closes[j] = max(base_price * 0.5, spike_price * decay)
    else:
        for j in range(fire_idx + 1, n):
            closes[j] = spike_price
    return [_candle(_candle_iso(start, i), closes[i], volumes[i]) for i in range(n)]


def _config(*, params: dict[str, Any] | None = None) -> BacktestConfig:
    """Build a vol_expansion_breakout BacktestConfig with test-sized defaults."""
    return BacktestConfig(
        strategy_family="vol_expansion_breakout",
        strategy_params=params
        if params is not None
        else {
            "vol_pct_lookback_bars": 30,
            "compression_pct_threshold": 0.30,
            "expansion_pct_threshold": 0.90,
            "breakout_lookback_bars": 10,
            "time_stop_bars": 20,
            "per_leg_stop_pct": 0.05,
            "position_pct": 0.05,
            "cooldown_bars": 5,
        },
        symbol="ETH-USDT",
    )


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_vol_expansion_breakout_end_to_end() -> None:
    """Clean compress→expand pattern fires at least one long trade."""
    candles = _compress_expand_candles(n=80)
    result = run_backtest(candles, _config())
    assert result.evaluation.total_trades >= 1
    assert result.trades[0].direction == "long"
    assert len(result.equity_curve) == len(candles)
    last_eq = result.equity_curve[-1][1]
    assert result.final_equity == pytest.approx(last_eq, rel=1e-6, abs=1e-3)
    for trade in result.trades:
        assert trade.symbol == "ETH-USDT"
        assert trade.exit_reason in (
            "time_stop",
            "per_leg_stop",
            "end_of_series",
        )


# ---------------------------------------------------------------------------
# No auxiliary inputs required
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_vol_expansion_breakout_does_not_require_funding() -> None:
    """vol_expansion_breakout uses candles only — no funding_rates argument needed."""
    candles = _compress_expand_candles(n=80)
    # Verify it runs without funding_rates passed.
    result = run_backtest(candles, _config())
    assert isinstance(result.evaluation.total_trades, int)


@pytest.mark.unit
def test_run_backtest_vol_expansion_breakout_does_not_require_partner() -> None:
    """Single-symbol family — no partner_candles needed."""
    candles = _compress_expand_candles(n=80)
    result = run_backtest(candles, _config(), partner_candles=None)
    assert isinstance(result.evaluation.total_trades, int)


# ---------------------------------------------------------------------------
# Default params (production v1 lock: 720-bar window)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_default_params_no_trades_on_short_series() -> None:
    """Empty strategy_params → defaults (vol_pct_lookback_bars=720). On 80
    bars the warmup never completes, so no trade fires."""
    candles = _compress_expand_candles(n=80)
    result = run_backtest(candles, _config(params={}))
    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)


# ---------------------------------------------------------------------------
# Cost / accounting invariants
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_vol_expansion_breakout_costs_reduce_pnl() -> None:
    """Higher slippage + fees strictly reduce final equity."""
    candles = _compress_expand_candles(n=100, revert=False)
    cheap_cfg = BacktestConfig(
        strategy_family="vol_expansion_breakout",
        strategy_params=_config().strategy_params,
        symbol="ETH-USDT",
        slippage_bps=0.0,
        fee_rate_bps=0.0,
    )
    expensive_cfg = BacktestConfig(
        strategy_family="vol_expansion_breakout",
        strategy_params=_config().strategy_params,
        symbol="ETH-USDT",
        slippage_bps=50.0,
        fee_rate_bps=50.0,
    )
    cheap = run_backtest(candles, cheap_cfg)
    expensive = run_backtest(candles, expensive_cfg)
    assert cheap.evaluation.total_trades == expensive.evaluation.total_trades
    if cheap.evaluation.total_trades > 0:
        assert expensive.final_equity < cheap.final_equity


# ---------------------------------------------------------------------------
# Regime filter (Tier 1 contract)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_vol_expansion_breakout_regime_filter_blocks() -> None:
    """When the regime filter excludes every bar, no trades fire."""
    candles = _compress_expand_candles(n=80)
    regime_history = ["ranging"] * len(candles)
    result = run_backtest(
        candles,
        _config(),
        regime_history=regime_history,
        regime_filter=frozenset({"breakout"}),
    )
    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)


@pytest.mark.unit
def test_run_backtest_vol_expansion_breakout_regime_filter_admits() -> None:
    """When the regime filter matches every bar, equals the no-filter baseline."""
    candles = _compress_expand_candles(n=80)
    regime_history = ["breakout"] * len(candles)
    baseline = run_backtest(candles, _config())
    filtered = run_backtest(
        candles,
        _config(),
        regime_history=regime_history,
        regime_filter=frozenset({"breakout"}),
    )
    assert filtered.evaluation.total_trades == baseline.evaluation.total_trades
    assert filtered.final_equity == pytest.approx(baseline.final_equity, abs=1e-6)


@pytest.mark.unit
def test_run_backtest_vol_expansion_breakout_rejects_partial_regime_args() -> None:
    """regime_filter + regime_history must travel together."""
    candles = _compress_expand_candles(n=80)
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        run_backtest(
            candles,
            _config(),
            regime_history=["breakout"] * len(candles),
            regime_filter=None,
        )


@pytest.mark.unit
def test_run_backtest_vol_expansion_breakout_rejects_misaligned_regime_history() -> None:
    """regime_history length must match candles length."""
    candles = _compress_expand_candles(n=80)
    with pytest.raises(ValueError, match="regime_history"):
        run_backtest(
            candles,
            _config(),
            regime_history=["breakout"] * (len(candles) - 5),
            regime_filter=frozenset({"breakout"}),
        )


# ---------------------------------------------------------------------------
# TradeRecord wiring (gross-of-fee identity)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_vol_expansion_breakout_trade_records_consistent() -> None:
    """TradeRecord fields populated correctly."""
    candles = _compress_expand_candles(n=100)
    result = run_backtest(candles, _config())
    if result.evaluation.total_trades == 0:
        pytest.skip("synthetic data did not produce a trade")
    for tr in result.trades:
        assert tr.symbol == "ETH-USDT"
        assert tr.direction == "long"
        assert tr.entry_price > 0.0
        assert tr.exit_price > 0.0
        assert tr.quantity > 0.0
        assert tr.fee >= 0.0
        assert tr.exit_reason in (
            "time_stop",
            "per_leg_stop",
            "end_of_series",
        )
