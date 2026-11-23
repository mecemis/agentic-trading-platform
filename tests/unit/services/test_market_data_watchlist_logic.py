"""Unit tests for the pure watchlist computations (no I/O)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from market_data_svc.watchlist.logic import (
    PriceWindow,
    WatchlistValidationError,
    advance,
    freshness_floor,
    initial_state,
    interval_of_source,
    normalize_exchange,
    normalize_symbol,
    pct_change,
    track_interval_candidates,
    track_interval_for,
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


@pytest.mark.unit
class TestEquityVenueSupport:
    """Equities lane E2.6: venue-aware validation, tracking and freshness."""

    def test_equity_ticker_accepted_on_equity_venue(self) -> None:
        assert normalize_symbol("aapl", exchange="alpaca") == "AAPL"

    def test_pair_form_rejected_on_equity_venue(self) -> None:
        with pytest.raises(WatchlistValidationError):
            normalize_symbol("BTC-USDT", exchange="alpaca")

    def test_plain_ticker_still_rejected_on_crypto_venue(self) -> None:
        with pytest.raises(WatchlistValidationError):
            normalize_symbol("AAPL", exchange="binance")

    def test_track_interval_pins_equities_to_1h(self) -> None:
        assert track_interval_for("alpaca", "1m") == "1h"
        assert track_interval_for("binance", "1m") == "1m"

    def test_weekend_equity_add_accepts_fridays_bar(self) -> None:
        # Sunday 2026-07-12 15:00Z: previous NYSE close was Friday 20:00Z.
        sunday = datetime(2026, 7, 12, 15, 0, tzinfo=UTC)
        floor = freshness_floor("alpaca", sunday, timedelta(hours=24))
        assert floor == datetime(2026, 7, 9, 20, 0, tzinfo=UTC), "24h of TRADABLE time before Friday close"
        # Friday's last 1h bar (open 19:00Z) is comfortably above the floor.
        assert datetime(2026, 7, 10, 19, 0, tzinfo=UTC) > floor

    def test_crypto_freshness_floor_is_plain_wall_clock(self) -> None:
        sunday = datetime(2026, 7, 12, 15, 0, tzinfo=UTC)
        assert freshness_floor("binance", sunday, timedelta(hours=24)) == sunday - timedelta(hours=24)


# --- interval ladder (added for the Squeeze Radar universe) ------------------


def test_crypto_ladder_falls_back_from_the_finest_interval() -> None:
    """The scan universe's only stored history is hourly — the derivatives
    ingester writes 1h for all ~120 symbols while the live 1m poller covers
    about ten. Pinning to 1m made every mid-cap the radar surfaces unwatchable,
    which is the opposite of useful: those are the ones worth watching."""
    assert track_interval_candidates("binance", "1m") == ("1m", "5m", "1h")


def test_ladder_does_not_duplicate_the_preferred_interval() -> None:
    assert track_interval_candidates("binance", "1h") == ("1h", "5m")


@pytest.mark.parametrize(
    ("source", "expected"),
    [("candle_1m", "1m"), ("candle_1h", "1h"), ("candle_5m", "5m")],
)
def test_entry_keeps_the_interval_it_was_created_with(source: str, expected: str) -> None:
    """An hourly-tracked pair must not silently start querying 1m data it does
    not have — it would stop updating and read as a flat market."""
    assert interval_of_source(source, fallback="1m") == expected


@pytest.mark.parametrize("source", ["", "candle_", "manual", "price_feed"])
def test_unparseable_source_falls_back(source: str) -> None:
    assert interval_of_source(source, fallback="1m") == "1m"
