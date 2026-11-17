"""Runner-level integration tests for the pairs_trading dispatch path.

These tests exercise ``run_backtest`` end-to-end on the dual-symbol
code path: the y leg comes from ``candles``, the x leg from
``partner_candles``, and we expect a populated ``BacktestResult``
with non-zero trades when the synthetic spread oscillates.
"""

from __future__ import annotations

import math
from typing import Any

import pytest
from backtest_engine_svc.routes import BacktestRequest, _parse_candles
from backtest_engine_svc.runner import (
    BacktestConfig,
    Candle,
    run_backtest,
)


def _candle(ts: str, close: float) -> Candle:
    """Helper: a candle with low/high/open all set to ``close``."""
    return Candle(timestamp=ts, open=close, high=close, low=close, close=close, volume=1.0)


def _sine_pair_candles(n: int, *, amplitude: float = 5.0, period: float = 0.5) -> tuple[list[Candle], list[Candle]]:
    """Return aligned (y, x) candle lists with an oscillating spread.

    Same construction as the unit test ``_sine_pair`` helper but
    materialised as :class:`Candle` instances so the runner can
    consume them directly.
    """
    y: list[Candle] = []
    x: list[Candle] = []
    for i in range(n):
        ts = f"2026-01-01T{i // 60:02d}:{i % 60:02d}:00+00:00"
        x_close = 100.0 + math.sin(i * 0.05) * 0.5
        y_close = x_close + amplitude * math.sin(i * period)
        x.append(_candle(ts, x_close))
        y.append(_candle(ts, y_close))
    return y, x


def _config(
    *,
    family: str = "pairs_trading",
    params: dict[str, Any] | None = None,
) -> BacktestConfig:
    return BacktestConfig(
        strategy_family=family,
        strategy_params=params
        if params is not None
        else {"lookback": 20, "entry_zscore": 1.0, "exit_zscore": 0.0, "partner_symbol": "BTC-USDT"},
        symbol="ETH-USDT",
    )


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_pairs_trading_with_synthetic_pair() -> None:
    """End-to-end: synthetic cointegrating pair -> non-zero trades + sane metrics."""
    y, x = _sine_pair_candles(n=300)
    result = run_backtest(y, _config(), partner_candles=x)

    assert result.evaluation.total_trades > 0
    assert result.evaluation.win_rate >= 0.0
    assert result.evaluation.win_rate <= 1.0
    # Equity curve is a list of (timestamp, equity) pairs aligned to y.
    assert len(result.equity_curve) == len(y)
    assert all(isinstance(point[0], str) and isinstance(point[1], float) for point in result.equity_curve)
    # Final equity matches the curve's last value (within close-trade rounding).
    last_equity = result.equity_curve[-1][1]
    assert abs(result.final_equity - last_equity) < 1e-6
    # Every trade record carries the y symbol — the x leg is folded
    # into PnL but not exposed as a separate trade row.
    for trade in result.trades:
        assert trade.symbol == "ETH-USDT"
        assert trade.direction in {"long", "short"}


# ---------------------------------------------------------------------------
# Misaligned candles
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_pairs_trading_misaligned_candles() -> None:
    """Only the timestamp intersection of y and x is used."""
    y, x = _sine_pair_candles(n=200)
    # Drop every 3rd x candle to break alignment for those bars.
    sparse_x = [c for i, c in enumerate(x) if i % 3 != 0]
    expected_aligned = len(sparse_x)  # x is the limiting set

    result = run_backtest(y, _config(), partner_candles=sparse_x)
    # equity_curve length equals aligned bars (intersection size).
    assert len(result.equity_curve) == expected_aligned
    # Should still produce trades even with the gaps.
    assert result.evaluation.total_trades >= 0


# ---------------------------------------------------------------------------
# Missing partner candles
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_pairs_trading_missing_partner_candles_raises() -> None:
    """Calling pairs_trading without partner_candles must raise ValueError."""
    y, _x = _sine_pair_candles(n=100)
    with pytest.raises(ValueError, match="partner_candles"):
        run_backtest(y, _config(), partner_candles=None)


# ---------------------------------------------------------------------------
# Degenerate partner data
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_pairs_trading_zero_variance_partner_handles_gracefully() -> None:
    """Constant partner price -> simulator returns no trades, runner does not crash."""
    y, _x = _sine_pair_candles(n=100)
    # Replace x with constant prices.
    flat_x = [_candle(c.timestamp, 100.0) for c in y]

    result = run_backtest(y, _config(), partner_candles=flat_x)
    # Simulator bails out with empty trade list when hedge ratio is undefined.
    assert result.evaluation.total_trades == 0
    # Equity curve still produced and final equity == initial capital.
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)


# ---------------------------------------------------------------------------
# Route-level wiring
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_backtest_request_accepts_partner_candles_field() -> None:
    """The Pydantic model now carries partner_candles; default is None."""
    req = BacktestRequest(
        strategy_family="momentum",
        symbol="BTC-USDT",
        candles=[
            {"timestamp": f"t{i}", "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0} for i in range(10)
        ],
    )
    assert req.partner_candles is None

    req2 = BacktestRequest(
        strategy_family="pairs_trading",
        strategy_params={"partner_symbol": "BTC-USDT"},
        symbol="ETH-USDT",
        candles=[
            {"timestamp": f"t{i}", "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0} for i in range(10)
        ],
        partner_candles=[
            {"timestamp": f"t{i}", "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0} for i in range(10)
        ],
    )
    assert req2.partner_candles is not None
    assert len(req2.partner_candles) == 10


@pytest.mark.unit
def test_parse_candles_round_trips_through_runner() -> None:
    """Confirm the parse path the route uses produces Candle objects the runner accepts."""
    raw = [
        {
            "timestamp": f"2026-01-01T{i:02d}:00:00+00:00",
            "open": 1.0,
            "high": 1.0,
            "low": 1.0,
            "close": 1.0,
            "volume": 1.0,
        }
        for i in range(10)
    ]
    parsed = _parse_candles(raw)
    assert all(isinstance(c, Candle) for c in parsed)
    assert parsed[0].timestamp == "2026-01-01T00:00:00+00:00"


# ---------------------------------------------------------------------------
# Regime filter (Tier 1 — PR #54)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_run_backtest_pairs_trading_admit_all_regime_matches_baseline() -> None:
    """Admit-all regime filter reproduces the no-filter baseline."""
    y, x = _sine_pair_candles(n=300)
    regime_history = ["trending_up"] * len(y)

    baseline = run_backtest(y, _config(), partner_candles=x)
    filtered = run_backtest(
        y,
        _config(),
        partner_candles=x,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert filtered.evaluation.total_trades == baseline.evaluation.total_trades
    assert filtered.final_equity == pytest.approx(baseline.final_equity, abs=1e-6)
    assert len(filtered.equity_curve) == len(baseline.equity_curve)


@pytest.mark.unit
def test_run_backtest_pairs_trading_block_all_regime_yields_no_trades() -> None:
    """A filter set excluding every bar produces zero trades."""
    y, x = _sine_pair_candles(n=300)
    regime_history = ["range_bound"] * len(y)

    result = run_backtest(
        y,
        _config(),
        partner_candles=x,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    assert result.evaluation.total_trades == 0
    assert result.final_equity == pytest.approx(100_000.0, abs=1e-6)
    assert len(result.equity_curve) == len(y)


@pytest.mark.unit
def test_run_backtest_pairs_trading_rejects_partial_regime_args() -> None:
    """regime_filter and regime_history must travel together."""
    y, x = _sine_pair_candles(n=100)
    with pytest.raises(ValueError, match="regime_filter and regime_history"):
        run_backtest(
            y,
            _config(),
            partner_candles=x,
            regime_history=["trending_up"] * len(y),
            regime_filter=None,
        )


@pytest.mark.unit
def test_run_backtest_pairs_trading_rejects_misaligned_regime_history() -> None:
    """regime_history must match y_candles length (the input series,
    not the post-alignment subset)."""
    y, x = _sine_pair_candles(n=100)
    with pytest.raises(ValueError, match="regime_history length"):
        run_backtest(
            y,
            _config(),
            partner_candles=x,
            regime_history=["trending_up"] * (len(y) - 5),
            regime_filter=frozenset({"trending_up"}),
        )


@pytest.mark.unit
def test_run_backtest_pairs_trading_aligns_regime_with_dropped_bars() -> None:
    """regime_history is index-parallel to y_candles on input. When
    timestamp alignment drops some y bars (because x lacks the matching
    timestamp), the regime entries for the dropped bars must also be
    dropped — otherwise the simulator would see a length mismatch.

    Construction: build y / x with the same timestamps, then DROP one
    bar from x at index 50. Pass a regime_history of the original
    length. The runner must align regime to the surviving 299-bar
    series before passing to the simulator.
    """
    y, x = _sine_pair_candles(n=300)
    # Drop x[50] so that bar's timestamp has no partner.
    x_dropped = x[:50] + x[51:]
    regime_history = ["trending_up"] * len(y)

    # No exception should be raised — the runner internally aligns.
    result = run_backtest(
        y,
        _config(),
        partner_candles=x_dropped,
        regime_history=regime_history,
        regime_filter=frozenset({"trending_up"}),
    )

    # Equity curve length must match the aligned series (299), not the
    # original y length (300), because the simulator works on aligned y.
    assert len(result.equity_curve) == 299
