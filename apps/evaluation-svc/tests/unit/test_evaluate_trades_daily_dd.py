"""Integration tests: evaluate_trades with strategy_capital_at_risk (Phase 8.1 / B8).

Verifies that is_degraded=True is set even when no other drift flags fire —
specifically the tsmom-bnb-v1 scenario of 5 intents in 24h, all losing,
where the older >=10-trade sample gates cannot engage.
"""

from datetime import UTC, datetime, timedelta

import pytest
from evaluation_svc.metrics import TradeRecord, evaluate_trades


def _iso(hours_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat()


def _make_trade(
    *,
    pnl: float,
    hours_ago: float,
    symbol: str = "BNBUSDT",
) -> TradeRecord:
    exit_ts = _iso(hours_ago)
    entry_ts = _iso(hours_ago + 1)
    return TradeRecord(
        symbol=symbol,
        direction="long",
        entry_price=300.0,
        exit_price=300.0 + (pnl / 1.0),  # approximate
        quantity=1.0,
        pnl=pnl,
        fee=0.0,
        slippage_bps=0.0,
        entry_at=entry_ts,
        exit_at=exit_ts,
        exit_reason="signal",
    )


@pytest.mark.unit
def test_evaluate_trades_daily_dd_breach_sets_is_degraded():
    """tsmom-bnb-v1 scenario: 5 intents in 24h, all losing.

    With only 5 trades, none of the existing _detect_drift flags can fire
    (they all need >=10 trades). But strategy_capital_at_risk is provided
    and the 24h loss exceeds 5% → is_degraded must be True.
    """
    trades = [
        _make_trade(pnl=-12.0, hours_ago=5),
        _make_trade(pnl=-15.0, hours_ago=4),
        _make_trade(pnl=-10.0, hours_ago=3),
        _make_trade(pnl=-13.0, hours_ago=2),
        _make_trade(pnl=-14.0, hours_ago=1),
    ]
    # Total loss = -$64 on $1000 capital = -6.4%, above -5% threshold.
    report = evaluate_trades(
        trades=trades,
        initial_capital=100_000.0,
        strategy_capital_at_risk=1000.0,
        daily_drawdown_threshold_pct=-5.0,
        daily_drawdown_min_trades=3,
    )
    assert report.is_degraded is True
    assert report.degradation_reason is not None
    assert "daily_drawdown_breach" in report.degradation_reason
    # drift_flags list must contain the new flag
    assert any("daily_drawdown_breach" in f for f in report.drift_flags)


@pytest.mark.unit
def test_evaluate_trades_no_breach_without_capital_at_risk():
    """Backward compat: when strategy_capital_at_risk is None, detector is skipped.

    Same 5-trade scenario — is_degraded stays False because the new detector
    is never invoked (old flags need >=10 trades to fire).
    """
    trades = [
        _make_trade(pnl=-12.0, hours_ago=5),
        _make_trade(pnl=-15.0, hours_ago=4),
        _make_trade(pnl=-10.0, hours_ago=3),
        _make_trade(pnl=-13.0, hours_ago=2),
        _make_trade(pnl=-14.0, hours_ago=1),
    ]
    report = evaluate_trades(
        trades=trades,
        initial_capital=100_000.0,
        # strategy_capital_at_risk NOT provided — detector must be skipped
    )
    assert report.is_degraded is False
    assert not any("daily_drawdown_breach" in f for f in report.drift_flags)


@pytest.mark.unit
def test_evaluate_trades_normal_drift_flags_still_work():
    """Existing drift flags are unaffected when capital_at_risk is None."""
    # 15 trades: 12 losers in last 10 → recent_loss_streak fires,
    # plus excessive_drawdown. is_degraded=True via the old path.
    trades = [
        TradeRecord(
            symbol="BTCUSDT",
            direction="long",
            entry_price=100.0,
            exit_price=100.0,
            quantity=1.0,
            pnl=-5.0,
            fee=0.0,
            slippage_bps=0.0,
            entry_at=_iso(200 - i * 10),
            exit_at=_iso(199 - i * 10),
            exit_reason="stop_loss",
        )
        for i in range(15)  # 15 losing trades → recent_loss_streak fires
    ]
    report = evaluate_trades(trades=trades, initial_capital=100_000.0)
    assert report.is_degraded is True
    assert any("recent_loss_streak" in f for f in report.drift_flags)
