"""Runner-level integration tests for the funding_arb dispatch path.

These tests exercise ``run_backtest`` end-to-end on the funding-arb
code path: candles + funding events flow through
``_run_funding_arb_backtest`` and we expect a populated
:class:`BacktestResult` with non-zero trades when funding rates are
persistently positive.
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


def _candle(ts: str, close: float) -> Candle:
    return Candle(timestamp=ts, open=close, high=close, low=close, close=close, volume=1.0)


def _flat_candles(n: int, *, start: datetime | None = None) -> list[Candle]:
    """``n`` consecutive 1h candles at price 100.0."""
    start = start or datetime(2026, 1, 1, tzinfo=UTC)
    out: list[Candle] = []
    for i in range(n):
        ts = (start + timedelta(hours=i)).isoformat()
        out.append(_candle(ts, 100.0))
    return out


def _funding_events(
    n: int,
    *,
    rate: float,
    start: datetime | None = None,
) -> list[dict[str, Any]]:
    """``n`` 8-hourly funding events at a constant rate."""
    start = start or datetime(2026, 1, 1, tzinfo=UTC)
    return [
        {
            "funding_time": (start + timedelta(hours=8 * i)).isoformat(),
            "funding_rate": rate,
        }
        for i in range(n)
    ]


def _config(*, params: dict[str, Any] | None = None) -> BacktestConfig:
    """Build a funding-arb BacktestConfig with sensible test defaults."""
    return BacktestConfig(
        strategy_family="funding_arb",
        strategy_params=params
        if params is not None
        else {
            "lookback_events": 3,
            "entry_threshold": 0.00005,
            "exit_threshold": 0.00002,
            "rebalance_every_bars": 8,
        },
        symbol="BTC-USDT",
    )


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_funding_arb_with_synthetic_data() -> None:
    """End-to-end: persistent +funding -> non-zero short trades."""
    candles = _flat_candles(80)
    rates = _funding_events(15, rate=0.0005)
    result = run_backtest(candles, _config(), funding_rates=rates)

    assert result.evaluation.total_trades > 0
    # First trade should be a short (positive funding regime).
    assert result.trades[0].direction == "short"
    assert len(result.equity_curve) == len(candles)
    last_equity = result.equity_curve[-1][1]
    assert result.final_equity == pytest.approx(last_equity, abs=1e-6)
    for trade in result.trades:
        assert trade.symbol == "BTC-USDT"
        assert trade.direction in {"long", "short"}
        assert trade.entry_at.startswith("2026-01-01")


# ---------------------------------------------------------------------------
# Required-input validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_funding_arb_missing_funding_rates_raises() -> None:
    """Calling run_backtest with funding_arb but no funding_rates raises."""
    candles = _flat_candles(80)
    with pytest.raises(ValueError, match="funding_arb requires funding_rates"):
        run_backtest(candles, _config())


# ---------------------------------------------------------------------------
# Misaligned input handling
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_funding_arb_aligns_misaligned_event_timestamps() -> None:
    """Out-of-order funding events are sorted before being fed to the simulator.

    The runner is responsible for providing the simulator with a
    monotonically-increasing time series — we assert it does not crash
    or produce garbage when the caller hands it an unsorted list.
    """
    candles = _flat_candles(80)
    sorted_rates = _funding_events(15, rate=0.0005)
    # Reverse-sort to break the simulator's invariant. The runner
    # parser must restore ascending order.
    shuffled = list(reversed(sorted_rates))
    result_unsorted = run_backtest(candles, _config(), funding_rates=shuffled)
    result_sorted = run_backtest(candles, _config(), funding_rates=sorted_rates)

    # Both runs must produce identical behaviour (same trade count and
    # same final equity to a tiny tolerance).
    assert result_unsorted.evaluation.total_trades == result_sorted.evaluation.total_trades
    assert result_unsorted.final_equity == pytest.approx(result_sorted.final_equity, abs=1e-6)


# ---------------------------------------------------------------------------
# Default params
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_funding_arb_default_params() -> None:
    """Empty strategy_params -> Makarov/Schoar defaults are applied.

    Defaults: lookback_events=21, rebalance_every_bars=8. With only
    80 candles (~10 funding periods) we don't have enough lookback to
    fire trades, but the runner must not crash and must produce a
    well-formed BacktestResult.
    """
    candles = _flat_candles(80)
    rates = _funding_events(10, rate=0.0005)
    result = run_backtest(candles, _config(params={}), funding_rates=rates)

    assert result.evaluation.total_trades >= 0
    assert len(result.equity_curve) == len(candles)
    assert result.final_equity > 0.0
    # Defaults imply lookback_events=21 > 10 events available, so no
    # trades should fire.
    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)


# ---------------------------------------------------------------------------
# Regime filter (Tier 1 — PR #51)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_funding_arb_regime_filter_blocks_all_signals() -> None:
    """When the regime filter excludes every bar, no trades fire.

    Persistent +funding usually triggers shorts, but if the regime is
    never in the filter set, the simulator must skip every signal eval
    and the result should be a flat equity curve with zero trades.
    """
    candles = _flat_candles(80)
    rates = _funding_events(15, rate=0.0005)
    regime_history = ["range_bound"] * len(candles)
    result = run_backtest(
        candles,
        _config(),
        funding_rates=rates,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)


@pytest.mark.unit
def test_run_backtest_funding_arb_regime_filter_admits_all_signals() -> None:
    """When the regime filter matches every bar, the result equals the
    no-filter baseline (parity invariant)."""
    candles = _flat_candles(80)
    rates = _funding_events(15, rate=0.0005)
    regime_history = ["trending_up"] * len(candles)

    baseline = run_backtest(candles, _config(), funding_rates=rates)
    filtered = run_backtest(
        candles,
        _config(),
        funding_rates=rates,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert filtered.evaluation.total_trades == baseline.evaluation.total_trades
    assert filtered.final_equity == pytest.approx(baseline.final_equity, abs=1e-6)


@pytest.mark.unit
def test_run_backtest_funding_arb_rejects_partial_regime_args() -> None:
    """regime_history and regime_filter must travel together."""
    candles = _flat_candles(80)
    rates = _funding_events(15, rate=0.0005)
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        run_backtest(
            candles,
            _config(),
            funding_rates=rates,
            regime_history=["trending_up"] * len(candles),
            regime_filter=None,
        )


@pytest.mark.unit
def test_run_backtest_funding_arb_rejects_misaligned_regime_history() -> None:
    """regime_history length must match candles length."""
    candles = _flat_candles(80)
    rates = _funding_events(15, rate=0.0005)
    with pytest.raises(ValueError, match="regime_history length"):
        run_backtest(
            candles,
            _config(),
            funding_rates=rates,
            regime_history=["trending_up"] * (len(candles) - 5),
            regime_filter=frozenset({"trending_up"}),
        )
