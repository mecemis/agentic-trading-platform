"""Tests for evaluation_svc.metrics — pure computation evaluation engine."""

from __future__ import annotations

import pytest
from evaluation_svc.metrics import (
    PortfolioEvaluation,
    TradeRecord,
    check_promotion_gates,
    compute_max_drawdown_pct,
    compute_sharpe_ratio,
    compute_sortino_ratio,
    evaluate_portfolio,
    evaluate_trades,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_trade(
    pnl: float,
    fee: float = 1.0,
    slippage_bps: float = 2.0,
    direction: str = "long",
    entry_price: float = 100.0,
    quantity: float = 1.0,
) -> TradeRecord:
    exit_price = entry_price + pnl / quantity if direction == "long" else entry_price - pnl / quantity
    return TradeRecord(
        symbol="BTCUSDT",
        direction=direction,
        entry_price=entry_price,
        exit_price=exit_price,
        quantity=quantity,
        pnl=pnl,
        fee=fee,
        slippage_bps=slippage_bps,
        entry_at="2025-01-01T00:00:00Z",
        exit_at="2025-01-01T01:00:00Z",
        exit_reason="signal",
    )


def _profitable_trades(n: int = 50) -> list[TradeRecord]:
    """Generate n trades with 60% win rate and positive expectancy."""
    trades = []
    for i in range(n):
        if i % 5 < 3:  # 60% winners
            trades.append(_make_trade(pnl=150.0, fee=2.0))
        else:
            trades.append(_make_trade(pnl=-80.0, fee=2.0))
    return trades


# ---------------------------------------------------------------------------
# evaluate_trades
# ---------------------------------------------------------------------------


class TestEvaluateTrades:
    def test_empty_trades_returns_empty_report(self) -> None:
        report = evaluate_trades([])
        assert report.total_trades == 0
        assert report.net_pnl == 0.0
        assert not report.is_degraded

    def test_single_winning_trade(self) -> None:
        trades = [_make_trade(pnl=100.0, fee=2.0)]
        report = evaluate_trades(trades)
        assert report.total_trades == 1
        assert report.winning_trades == 1
        assert report.losing_trades == 0
        assert report.win_rate == 1.0
        assert report.total_pnl == 100.0
        assert report.net_pnl == 98.0  # 100 - 2

    def test_mixed_trades_basic_metrics(self) -> None:
        trades = [
            _make_trade(pnl=200.0, fee=2.0),
            _make_trade(pnl=-50.0, fee=2.0),
            _make_trade(pnl=100.0, fee=2.0),
        ]
        report = evaluate_trades(trades)
        assert report.total_trades == 3
        assert report.winning_trades == 2
        assert report.losing_trades == 1
        assert report.win_rate == pytest.approx(2 / 3, abs=0.01)
        assert report.total_pnl == 250.0
        assert report.total_fees == 6.0

    def test_profit_factor(self) -> None:
        trades = [
            _make_trade(pnl=200.0),
            _make_trade(pnl=100.0),
            _make_trade(pnl=-50.0),
        ]
        report = evaluate_trades(trades)
        # profit_factor = gross_profit / gross_loss = 300 / 50 = 6.0
        assert report.profit_factor == pytest.approx(6.0)

    def test_expectancy(self) -> None:
        trades = [_make_trade(pnl=100.0), _make_trade(pnl=-60.0)]
        report = evaluate_trades(trades)
        assert report.expectancy == pytest.approx(20.0)

    def test_return_on_capital(self) -> None:
        trades = [_make_trade(pnl=1000.0, fee=10.0)]
        report = evaluate_trades(trades, initial_capital=10_000.0)
        # ROC = (1000 - 10) / 10000 * 100 = 9.9%
        assert report.return_on_capital == pytest.approx(9.9)

    def test_many_trades_computes_sharpe(self) -> None:
        trades = _profitable_trades(50)
        report = evaluate_trades(trades)
        assert report.sharpe_ratio is not None
        assert report.sortino_ratio is not None

    def test_degraded_flag_set_on_many_drift_flags(self) -> None:
        # All losers → low win rate, low sharpe, negative expectancy
        trades = [_make_trade(pnl=-100.0) for _ in range(30)]
        report = evaluate_trades(trades)
        assert report.is_degraded
        assert len(report.drift_flags) >= 2


# ---------------------------------------------------------------------------
# Risk-adjusted ratios
# ---------------------------------------------------------------------------


class TestRiskRatios:
    def test_sharpe_ratio_positive_returns(self) -> None:
        # Positive mean return with realistic (non-zero) volatility. A
        # constant-return series has zero stddev and is correctly
        # handled as None (see test_sharpe_ratio_zero_volatility below),
        # so we need variance here for Sharpe to be defined.
        returns = [0.01 + ((-1) ** i) * 0.002 for i in range(100)]
        sharpe = compute_sharpe_ratio(returns)
        assert sharpe is not None
        assert sharpe > 0

    def test_sharpe_ratio_insufficient_data(self) -> None:
        assert compute_sharpe_ratio([0.01]) is None

    def test_sharpe_ratio_zero_volatility(self) -> None:
        # All identical returns → zero std → None
        assert compute_sharpe_ratio([0.01, 0.01, 0.01]) is None

    def test_sortino_ignores_upside(self) -> None:
        # Mix of ups and downs; sortino should differ from sharpe
        returns = [0.02, -0.01, 0.03, -0.005, 0.01]
        sharpe = compute_sharpe_ratio(returns)
        sortino = compute_sortino_ratio(returns)
        assert sharpe is not None
        assert sortino is not None
        # Sortino typically higher than Sharpe when upside > downside
        assert sortino >= sharpe


# ---------------------------------------------------------------------------
# Drawdown
# ---------------------------------------------------------------------------


class TestDrawdown:
    def test_no_drawdown_on_monotonic_increase(self) -> None:
        equities = [100, 110, 120, 130]
        assert compute_max_drawdown_pct(equities) == 0.0

    def test_drawdown_calculation(self) -> None:
        equities = [100, 120, 90, 110]
        # Peak 120, trough 90 → (120 - 90) / 120 * 100 = 25.0%
        assert compute_max_drawdown_pct(equities) == 25.0

    def test_single_element(self) -> None:
        assert compute_max_drawdown_pct([100]) == 0.0


# ---------------------------------------------------------------------------
# Promotion gates
# ---------------------------------------------------------------------------


class TestPromotionGates:
    def test_all_gates_pass_for_strong_strategy(self) -> None:
        trades = _profitable_trades(50)
        # Provide a varied cohort so DSR can be computed (López de
        # Prado §14.7.3 — DSR is None when V[{SR_n}] is undefined,
        # which the gate fails closed on). Without a cohort the
        # ``min_dsr`` gate blocks even a perfectly strong strategy.
        report = evaluate_trades(trades, sr_trials_in_cohort=[0.5, 0.8, 1.0, 1.3, 0.6])
        gates = check_promotion_gates(report, "backtested")
        blocking = [g for g in gates if not g.passed]
        # Strong strategy should pass backtested gates
        assert len(blocking) == 0, f"Blocking: {[g.gate_name for g in blocking]}"

    def test_insufficient_trades_blocks(self) -> None:
        trades = _profitable_trades(5)
        report = evaluate_trades(trades)
        gates = check_promotion_gates(report, "backtested")
        gate_names = {g.gate_name: g for g in gates}
        assert not gate_names["min_trades"].passed

    def test_tighter_thresholds_at_approved_stage(self) -> None:
        trades = _profitable_trades(50)
        report = evaluate_trades(trades)
        bt_gates = check_promotion_gates(report, "backtested")
        ap_gates = check_promotion_gates(report, "approved")
        bt_blocking = len([g for g in bt_gates if not g.passed])
        ap_blocking = len([g for g in ap_gates if not g.passed])
        # approved should be at least as strict as backtested
        assert ap_blocking >= bt_blocking

    def test_degraded_strategy_blocked(self) -> None:
        trades = [_make_trade(pnl=-100.0) for _ in range(30)]
        report = evaluate_trades(trades)
        gates = check_promotion_gates(report, "backtested")
        gate_names = {g.gate_name: g for g in gates}
        assert not gate_names["no_degradation"].passed


# ---------------------------------------------------------------------------
# Portfolio evaluation
# ---------------------------------------------------------------------------


class TestPortfolioEvaluation:
    def test_basic_portfolio_evaluation(self) -> None:
        from evaluation_svc.metrics import EquityPoint

        curve = [
            EquityPoint(timestamp="2025-01-01T00:00:00Z", equity=100000, drawdown_pct=0, position_count=0),
            EquityPoint(timestamp="2025-01-02T00:00:00Z", equity=101000, drawdown_pct=0, position_count=1),
            EquityPoint(timestamp="2025-01-03T00:00:00Z", equity=99500, drawdown_pct=1.49, position_count=1),
            EquityPoint(timestamp="2025-01-04T00:00:00Z", equity=102000, drawdown_pct=0, position_count=0),
        ]
        strat_pnls = {"momentum_btc": [1000.0, -1500.0, 2500.0]}
        asset_pnls = {"BTCUSDT": [1000.0, -1500.0, 2500.0]}

        result = evaluate_portfolio(curve, strat_pnls, asset_pnls)
        assert isinstance(result, PortfolioEvaluation)
        assert result.portfolio_max_drawdown_pct > 0
        assert "momentum_btc" in result.strategy_attribution
        assert "BTCUSDT" in result.asset_attribution
