"""Tests for the 24h drawdown-conditional pause detector (Phase 8.1 / B8)."""

from datetime import UTC, datetime, timedelta

import pytest
from evaluation_svc.metrics import TradeRecord, _detect_daily_drawdown_breach


def _iso(hours_ago: float) -> str:
    """Return an ISO 8601 UTC string for a point hours_ago hours in the past."""
    return (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat()


def _make_trade(
    *,
    pnl: float,
    hours_ago: float,
    symbol: str = "BTCUSDT",
) -> TradeRecord:
    """Build a TradeRecord with exit_at set to hours_ago hours in the past.

    TradeRecord uses exit_at: str (ISO timestamp), not a datetime object.
    """
    exit_ts = _iso(hours_ago)
    entry_ts = _iso(hours_ago + 1)
    return TradeRecord(
        symbol=symbol,
        direction="long",
        entry_price=100.0,
        exit_price=100.0,
        quantity=1.0,
        pnl=pnl,
        fee=0.0,
        slippage_bps=0.0,
        entry_at=entry_ts,
        exit_at=exit_ts,
        exit_reason="signal",
    )


@pytest.mark.unit
def test_no_breach_when_no_trades():
    result = _detect_daily_drawdown_breach(
        trades=[],
        strategy_capital_at_risk=1000.0,
    )
    assert result is None


@pytest.mark.unit
def test_no_breach_when_below_min_trades():
    """Only 2 trades in 24h, even if both lose hard — don't fire."""
    trades = [
        _make_trade(pnl=-30.0, hours_ago=5),
        _make_trade(pnl=-30.0, hours_ago=3),
    ]
    result = _detect_daily_drawdown_breach(
        trades=trades,
        strategy_capital_at_risk=1000.0,
        min_trades_in_window=3,
    )
    assert result is None


@pytest.mark.unit
def test_breach_fires_at_5pct_loss_with_3_trades():
    """3 trades, cumulative -$60 on $1000 capital = -6% > -5% threshold."""
    trades = [
        _make_trade(pnl=-20.0, hours_ago=5),
        _make_trade(pnl=-20.0, hours_ago=3),
        _make_trade(pnl=-20.0, hours_ago=1),
    ]
    result = _detect_daily_drawdown_breach(
        trades=trades,
        strategy_capital_at_risk=1000.0,
        threshold_pct=-5.0,
        min_trades_in_window=3,
    )
    assert result is not None
    assert "daily_drawdown_breach" in result


@pytest.mark.unit
def test_no_breach_when_above_threshold():
    """3 trades, cumulative -$30 on $1000 = -3% — above -5% threshold, no fire."""
    trades = [
        _make_trade(pnl=-10.0, hours_ago=5),
        _make_trade(pnl=-10.0, hours_ago=3),
        _make_trade(pnl=-10.0, hours_ago=1),
    ]
    result = _detect_daily_drawdown_breach(
        trades=trades,
        strategy_capital_at_risk=1000.0,
        threshold_pct=-5.0,
        min_trades_in_window=3,
    )
    assert result is None


@pytest.mark.unit
def test_no_breach_when_capital_zero():
    """Defensive: capital_at_risk=0 → skip (avoid div-by-zero)."""
    trades = [
        _make_trade(pnl=-20.0, hours_ago=5),
        _make_trade(pnl=-20.0, hours_ago=3),
        _make_trade(pnl=-20.0, hours_ago=1),
    ]
    result = _detect_daily_drawdown_breach(
        trades=trades,
        strategy_capital_at_risk=0.0,
    )
    assert result is None


@pytest.mark.unit
def test_old_trades_excluded():
    """Trades older than 24h don't count toward the window."""
    trades = [
        _make_trade(pnl=-100.0, hours_ago=48),  # outside window
        _make_trade(pnl=-100.0, hours_ago=36),  # outside window
        _make_trade(pnl=-100.0, hours_ago=30),  # outside window
        _make_trade(pnl=-10.0, hours_ago=5),  # in window — only 1, below min
    ]
    result = _detect_daily_drawdown_breach(
        trades=trades,
        strategy_capital_at_risk=1000.0,
        threshold_pct=-5.0,
        min_trades_in_window=3,
    )
    # Only 1 trade in 24h window — below min_trades → no fire
    assert result is None


@pytest.mark.unit
def test_partial_window_mixed():
    """Some old trades, some recent. Only recent trades count."""
    trades = [
        _make_trade(pnl=-50.0, hours_ago=48),  # outside window
        _make_trade(pnl=-30.0, hours_ago=10),  # inside
        _make_trade(pnl=-30.0, hours_ago=5),  # inside
        _make_trade(pnl=-30.0, hours_ago=1),  # inside
    ]
    result = _detect_daily_drawdown_breach(
        trades=trades,
        strategy_capital_at_risk=1000.0,
        threshold_pct=-5.0,
        min_trades_in_window=3,
    )
    # 3 recent trades summing to -$90 = -9% on $1000 → fires
    assert result is not None
    assert "daily_drawdown_breach" in result
    assert "trades_in_24h=3" in result
