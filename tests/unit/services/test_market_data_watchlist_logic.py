"""Unit tests for the pure watchlist computations (no I/O)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from market_data_svc.watchlist.logic import (
    PriceWindow,
    WatchlistValidationError,
    advance,
    initial_state,
    normalize_exchange,
    normalize_symbol,
    pct_change,
)

pytestmark = pytest.mark.unit

T0 = datetime(2026, 7, 7, 12, 0, tzinfo=UTC)


def _window(
    *,
    high: float,
    low: float,
    last_close: float,
    minutes_after: int = 1,
) -> PriceWindow:
    return PriceWindow(
        high=high,
        low=low,
        last_close=last_close,
        last_open_time=T0 + timedelta(minutes=minutes_after),
        last_close_time=T0 + timedelta(minutes=minutes_after + 1),
    )


class TestNormalization:
    def test_normalize_symbol_uppercases_and_trims(self) -> None:
        assert normalize_symbol("  btc-usdt ") == "BTC-USDT"

    @pytest.mark.parametrize("bad", ["BTCUSDT", "BTC/USDT", "", "-USDT", "BTC-", "btc usdt", "B" * 25 + "-USDT"])
    def test_normalize_symbol_rejects_malformed(self, bad: str) -> None:
        with pytest.raises(WatchlistValidationError):
            normalize_symbol(bad)

    def test_normalize_exchange_lowercases(self) -> None:
        assert normalize_exchange(" Binance ") == "binance"

    def test_normalize_exchange_rejects_blank(self) -> None:
        with pytest.raises(WatchlistValidationError):
            normalize_exchange("   ")


class TestPctChange:
    def test_gain_matches_spec_example(self) -> None:
        # BTC-USDT added at 100_000: 105_000 → +5.00%
        assert pct_change(105_000.0, 100_000.0) == pytest.approx(5.0)

    def test_loss_matches_spec_example(self) -> None:
        # 96_000 → -4.00%
        assert pct_change(96_000.0, 100_000.0) == pytest.approx(-4.0)


class TestInitialState:
    def test_extremes_start_at_entry_price(self) -> None:
        state = initial_state(entry_price=100_000.0, entry_time=T0, entry_candle_open_time=T0 - timedelta(minutes=1))

        assert state.entry_price == 100_000.0
        assert state.last_price == 100_000.0
        assert state.highest_price == 100_000.0
        assert state.lowest_price == 100_000.0
        assert state.current_change_pct == pytest.approx(0.0)
        assert state.max_gain_pct == pytest.approx(0.0)
        assert state.max_drawdown_pct == pytest.approx(0.0)


class TestAdvance:
    def test_rising_window_updates_last_high_and_gain(self) -> None:
        state = initial_state(entry_price=100_000.0, entry_time=T0, entry_candle_open_time=T0)

        advanced = advance(state, _window(high=110_000.0, low=99_500.0, last_close=105_000.0))

        assert advanced.last_price == 105_000.0
        assert advanced.current_change_pct == pytest.approx(5.0)
        assert advanced.highest_price == 110_000.0
        assert advanced.max_gain_pct == pytest.approx(10.0)
        assert advanced.lowest_price == 99_500.0

    def test_falling_window_updates_last_low_and_drawdown(self) -> None:
        state = initial_state(entry_price=100_000.0, entry_time=T0, entry_candle_open_time=T0)

        advanced = advance(state, _window(high=100_100.0, low=92_000.0, last_close=96_000.0))

        assert advanced.last_price == 96_000.0
        assert advanced.current_change_pct == pytest.approx(-4.0)
        assert advanced.lowest_price == 92_000.0
        assert advanced.max_drawdown_pct == pytest.approx(-8.0)
        assert advanced.highest_price == 100_100.0

    def test_extremes_are_monotonic_across_windows(self) -> None:
        state = initial_state(entry_price=100_000.0, entry_time=T0, entry_candle_open_time=T0)

        after_spike = advance(state, _window(high=110_000.0, low=100_000.0, last_close=101_000.0))
        after_dip = advance(after_spike, _window(high=101_000.0, low=92_000.0, last_close=96_000.0, minutes_after=2))

        # Highest survives the later dip; lowest survives the earlier spike.
        assert after_dip.highest_price == 110_000.0
        assert after_dip.lowest_price == 92_000.0
        assert after_dip.max_gain_pct == pytest.approx(10.0)
        assert after_dip.max_drawdown_pct == pytest.approx(-8.0)
        assert after_dip.current_change_pct == pytest.approx(-4.0)

    def test_entry_price_never_changes(self) -> None:
        state = initial_state(entry_price=100_000.0, entry_time=T0, entry_candle_open_time=T0)

        for i, (high, low, close) in enumerate([(110_000, 99_000, 105_000), (120_000, 90_000, 91_000)]):
            state = advance(state, _window(high=high, low=low, last_close=close, minutes_after=i + 1))

        assert state.entry_price == 100_000.0

    def test_none_window_returns_identity(self) -> None:
        state = initial_state(entry_price=100_000.0, entry_time=T0, entry_candle_open_time=T0)

        assert advance(state, None) is state

    def test_cursor_advances_to_window_tail(self) -> None:
        state = initial_state(entry_price=100_000.0, entry_time=T0, entry_candle_open_time=T0)
        window = _window(high=101_000.0, low=99_000.0, last_close=100_500.0, minutes_after=7)

        advanced = advance(state, window)

        assert advanced.last_candle_open_time == window.last_open_time
        assert advanced.last_price_at == window.last_close_time
