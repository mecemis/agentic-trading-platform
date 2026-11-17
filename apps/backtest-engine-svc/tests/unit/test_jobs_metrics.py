"""Unit tests for backtest result derivations (pure)."""

from __future__ import annotations

from backtest_engine_svc.jobs.metrics import (
    MIN_SAMPLE_TRADES,
    avg_trade,
    build_warnings,
    drawdown_curve,
    long_short_breakdown,
    per_regime_breakdown,
    return_pct,
    total_fees_and_slippage,
)
from evaluation_svc.metrics import TradeRecord


def _trade(direction: str, pnl: float, *, fee: float = 1.0, entry_at: str = "2026-01-01T00:00:00+00:00") -> TradeRecord:
    return TradeRecord(
        symbol="BTC-USDT",
        direction=direction,
        entry_price=100.0,
        exit_price=110.0,
        quantity=1.0,
        pnl=pnl,
        fee=fee,
        slippage_bps=5.0,
        entry_at=entry_at,
        exit_at="2026-01-02T00:00:00+00:00",
        exit_reason="signal",
    )


def test_drawdown_curve_tracks_peak() -> None:
    curve = [("t0", 100.0), ("t1", 120.0), ("t2", 90.0), ("t3", 120.0)]
    dd = drawdown_curve(curve)
    assert dd[0][1] == 0.0
    assert dd[1][1] == 0.0  # new peak
    assert dd[2][1] == -25.0  # 90 vs peak 120
    assert dd[3][1] == 0.0  # recovered


def test_long_short_breakdown_splits_by_direction() -> None:
    trades = [_trade("long", 50.0), _trade("long", -20.0), _trade("short", 30.0)]
    long_b, short_b = long_short_breakdown(trades)
    assert long_b.count == 2
    assert long_b.pnl == (50 - 1) + (-20 - 1)  # net of fee
    assert short_b.count == 1
    assert short_b.pnl == 30 - 1


def test_per_regime_breakdown_none_without_context() -> None:
    assert per_regime_breakdown([_trade("long", 10.0)], None) is None


def test_per_regime_breakdown_buckets_by_entry_regime() -> None:
    trades = [
        _trade("long", 10.0, entry_at="2026-01-01T00:00:00+00:00"),
        _trade("short", 5.0, entry_at="2026-01-02T00:00:00+00:00"),
    ]
    regimes = {"2026-01-01T00:00:00+00:00": "bull", "2026-01-02T00:00:00+00:00": "bear"}
    out = per_regime_breakdown(trades, regimes)
    assert out is not None
    assert out["bull"]["count"] == 1
    assert out["bear"]["pnl"] == 4.0  # 5 - 1 fee


def test_total_fees_and_slippage() -> None:
    trades = [_trade("long", 10.0, fee=2.0), _trade("short", 5.0, fee=3.0)]
    fees, slippage = total_fees_and_slippage(trades)
    assert fees == 5.0
    # slippage per trade = |100*1| * 5/10000 = 0.05, ×2 = 0.10
    assert slippage == 0.1


def test_return_pct_and_avg_trade() -> None:
    assert return_pct(5000.0, 100_000.0) == 5.0
    assert return_pct(1.0, 0.0) is None
    assert avg_trade(100.0, 4) == 25.0
    assert avg_trade(100.0, 0) is None


def test_build_warnings_small_sample_and_killed() -> None:
    w = build_warnings(
        total_trades=5,
        expected_candles=1000,
        actual_candles=1000,
        coverage_gaps=0,
        data_stale=False,
        status_label="KILLED",
        window_valid=True,
    )
    assert any("insufficient sample" in m for m in w)
    assert any("KILLED" in m for m in w)


def test_build_warnings_incomplete_and_stale() -> None:
    w = build_warnings(
        total_trades=MIN_SAMPLE_TRADES + 10,
        expected_candles=1000,
        actual_candles=600,
        coverage_gaps=2,
        data_stale=True,
        status_label="LIVE",
        window_valid=True,
    )
    assert any("incomplete market data" in m for m in w)
    assert any("gap" in m for m in w)
    assert any("stale" in m for m in w)
    assert not any("insufficient sample" in m for m in w)


def test_build_warnings_clean_run_empty() -> None:
    w = build_warnings(
        total_trades=100,
        expected_candles=1000,
        actual_candles=1000,
        coverage_gaps=0,
        data_stale=False,
        status_label="LIVE",
        window_valid=True,
    )
    assert w == []
