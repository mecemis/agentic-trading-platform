"""Unit tests for the pure levels computations (no I/O)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Literal

import pytest
from market_data_svc.candle_query import CandleRow
from market_data_svc.levels.logic import (
    MIN_CANDLES,
    LevelsComputationError,
    Swing,
    build_zones,
    cluster_levels,
    compute_bias,
    compute_levels,
    compute_pivots,
    ema_last,
    find_swings,
    wilder_atr,
    wilder_rsi,
)

pytestmark = pytest.mark.unit

T0 = datetime(2026, 7, 1, 0, 0, tzinfo=UTC)


def _candle(
    i: int,
    *,
    open_: float,
    high: float,
    low: float,
    close: float,
    step: timedelta = timedelta(hours=1),
) -> CandleRow:
    t = T0 + step * i
    return CandleRow(
        open_time=t,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=1.0,
        quote_volume=1.0,
        trade_count=1,
    )


def _flat(i: int, price: float, *, spread: float = 0.5, step: timedelta = timedelta(hours=1)) -> CandleRow:
    return _candle(i, open_=price, high=price + spread, low=price - spread, close=price, step=step)


def _wave(count: int, *, base: float = 100.0, amplitude: float = 5.0, period: int = 20) -> list[CandleRow]:
    """Sinusoidal price path — clean repeated swing highs/lows."""
    candles: list[CandleRow] = []
    for i in range(count):
        mid = base + amplitude * math.sin(2.0 * math.pi * i / period)
        candles.append(_candle(i, open_=mid, high=mid + 1.0, low=mid - 1.0, close=mid))
    return candles


class TestIndicators:
    def test_atr_of_constant_range_candles_equals_range(self) -> None:
        candles = [_flat(i, 100.0) for i in range(30)]

        atr = wilder_atr(candles)

        assert atr == pytest.approx(1.0)

    def test_atr_requires_period_plus_one_candles(self) -> None:
        assert wilder_atr([_flat(i, 100.0) for i in range(14)]) is None

    def test_ema_of_constant_series_is_the_constant(self) -> None:
        assert ema_last([100.0] * 60, 20) == pytest.approx(100.0)

    def test_ema_short_series_is_none(self) -> None:
        assert ema_last([100.0] * 19, 20) is None

    def test_rsi_all_gains_is_100(self) -> None:
        values = [100.0 + i for i in range(30)]

        assert wilder_rsi(values) == pytest.approx(100.0)

    def test_rsi_all_losses_is_0(self) -> None:
        values = [100.0 - i for i in range(30)]

        assert wilder_rsi(values) == pytest.approx(0.0)

    def test_rsi_flat_series_is_neutral_50(self) -> None:
        assert wilder_rsi([100.0] * 30) == pytest.approx(50.0)

    def test_rsi_short_series_is_none(self) -> None:
        assert wilder_rsi([100.0] * 14) is None


class TestFindSwings:
    def test_detects_isolated_peak_and_trough(self) -> None:
        prices = [100.0] * 10
        candles = [_flat(i, p) for i, p in enumerate(prices)]
        candles[5] = _candle(5, open_=100.0, high=105.0, low=95.0, close=100.0)

        swings = find_swings(candles, wing=3)

        kinds = {(s.kind, s.price) for s in swings}
        assert ("high", 105.0) in kinds
        assert ("low", 95.0) in kinds

    def test_plateau_yields_single_swing_at_first_bar(self) -> None:
        candles = [_flat(i, 100.0) for i in range(12)]
        candles[5] = _candle(5, open_=100.0, high=105.0, low=99.5, close=100.0)
        candles[6] = _candle(6, open_=100.0, high=105.0, low=99.5, close=100.0)

        swings = [s for s in find_swings(candles, wing=3) if s.kind == "high"]

        assert len(swings) == 1
        assert swings[0].index == 5

    def test_edges_are_never_swings(self) -> None:
        candles = [_flat(i, 100.0 + i) for i in range(10)]

        swings = find_swings(candles, wing=3)

        assert all(3 <= s.index <= 6 for s in swings)


class TestClusterLevels:
    def _swing(self, price: float, *, hours: int = 0, kind: Literal["high", "low"] = "high") -> Swing:
        return Swing(index=hours, time=T0 + timedelta(hours=hours), price=price, kind=kind)

    def test_adjacent_swings_merge_into_one_level(self) -> None:
        swings = [self._swing(100.0), self._swing(100.2, hours=5), self._swing(100.1, hours=9)]

        levels = cluster_levels(swings, tolerance=0.5, last_close=102.0, recency_cutoff=T0 + timedelta(hours=100))

        assert len(levels) == 1
        assert levels[0].touches == 3
        assert levels[0].price == pytest.approx(100.1)
        assert levels[0].kind == "support"

    def test_distant_swings_stay_separate_levels(self) -> None:
        swings = [self._swing(100.0), self._swing(100.4, hours=1), self._swing(100.8, hours=2)]

        levels = cluster_levels(swings, tolerance=0.5, last_close=99.0, recency_cutoff=T0 + timedelta(hours=100))

        assert len(levels) == 2
        assert all(level.kind == "resistance" for level in levels)

    def test_recent_touch_earns_strength_bonus(self) -> None:
        cutoff = T0 + timedelta(hours=50)
        stale = [self._swing(100.0, hours=0), self._swing(100.0, hours=1)]
        fresh = [self._swing(200.0, hours=60), self._swing(200.0, hours=61)]

        levels = cluster_levels(stale + fresh, tolerance=0.5, last_close=150.0, recency_cutoff=cutoff)

        by_price = {round(level.price): level for level in levels}
        assert by_price[200].strength == pytest.approx(3.0)  # 2 touches + recency bonus
        assert by_price[100].strength == pytest.approx(2.0)

    def test_caps_at_max_levels_keeping_strongest(self) -> None:
        swings = [self._swing(100.0 + 10 * n, hours=n) for n in range(6)]
        swings += [self._swing(100.0, hours=10), self._swing(100.0, hours=11)]  # strengthen 100

        levels = cluster_levels(
            swings, tolerance=0.5, last_close=99.0, recency_cutoff=T0 + timedelta(hours=100), max_levels=3
        )

        assert len(levels) == 3
        assert any(level.price == pytest.approx(100.0) for level in levels)


class TestBuildZones:
    def test_zone_band_is_atr_fraction_around_level(self) -> None:
        swings = [Swing(index=0, time=T0, price=100.0, kind="low")]
        levels = cluster_levels(swings, tolerance=0.5, last_close=105.0, recency_cutoff=T0)

        zones = build_zones(levels, atr=4.0)

        assert len(zones) == 1
        assert zones[0].kind == "accumulation"
        assert zones[0].low == pytest.approx(99.0)
        assert zones[0].high == pytest.approx(101.0)
        assert zones[0].level_price == pytest.approx(100.0)

    def test_keeps_only_strongest_per_side(self) -> None:
        swings = [Swing(index=n, time=T0 + timedelta(hours=n), price=90.0 - n, kind="low") for n in range(5)]
        levels = cluster_levels(swings, tolerance=0.1, last_close=105.0, recency_cutoff=T0)

        zones = build_zones(levels, atr=1.0, zone_count=2)

        assert len(zones) == 2
        assert all(zone.kind == "accumulation" for zone in zones)


class TestComputePivots:
    def _day_candles(self, day: datetime, *, high: float, low: float, close: float) -> list[CandleRow]:
        candles = []
        for hour in range(24):
            t = day + timedelta(hours=hour)
            i = int((t - T0) / timedelta(hours=1))
            bar_high = high if hour == 12 else close
            bar_low = low if hour == 6 else close
            candles.append(_candle(i, open_=close, high=bar_high, low=bar_low, close=close))
        return candles

    def test_daily_pivots_from_prior_completed_day(self) -> None:
        d0 = datetime(2026, 7, 5, tzinfo=UTC)
        d1 = datetime(2026, 7, 6, tzinfo=UTC)
        d2 = datetime(2026, 7, 7, tzinfo=UTC)
        candles = (
            self._day_candles(d0, high=101.0, low=99.0, close=100.0)
            + self._day_candles(d1, high=110.0, low=90.0, close=100.0)
            + self._day_candles(d2, high=103.0, low=97.0, close=100.0)[:12]
        )

        pivots = compute_pivots(candles, weekly=False)

        assert pivots is not None
        assert pivots.period == "day"
        assert pivots.period_start == d1
        assert pivots.pp == pytest.approx(100.0)
        assert pivots.r1 == pytest.approx(110.0)
        assert pivots.s1 == pytest.approx(90.0)
        assert pivots.r2 == pytest.approx(120.0)
        assert pivots.s2 == pytest.approx(80.0)
        assert pivots.r3 == pytest.approx(130.0)
        assert pivots.s3 == pytest.approx(70.0)

    def test_none_when_data_starts_inside_prior_period(self) -> None:
        d1 = datetime(2026, 7, 6, 6, 0, tzinfo=UTC)  # starts mid prior-day
        d2 = datetime(2026, 7, 7, tzinfo=UTC)
        candles = self._day_candles(d1, high=110.0, low=90.0, close=100.0)[:18]
        candles += self._day_candles(d2, high=103.0, low=97.0, close=100.0)[:6]

        assert compute_pivots(candles, weekly=False) is None

    def test_weekly_pivots_use_prior_iso_week(self) -> None:
        # Last candle Wed 2026-07-08 → prior ISO week starts Mon 2026-06-29.
        start = datetime(2026, 6, 25, tzinfo=UTC)
        candles = []
        for day_offset in range(14):
            day = start + timedelta(days=day_offset)
            candles += self._day_candles(day, high=110.0, low=90.0, close=100.0)

        pivots = compute_pivots(candles, weekly=True)

        assert pivots is not None
        assert pivots.period == "week"
        assert pivots.period_start == datetime(2026, 6, 29, tzinfo=UTC)

    def test_none_on_empty_input(self) -> None:
        assert compute_pivots([], weekly=False) is None


class TestComputeBias:
    def test_steady_uptrend_reads_up(self) -> None:
        candles = [
            _candle(i, open_=100 + i * 0.5, high=100.3 + i * 0.5, low=99.7 + i * 0.5, close=100 + i * 0.5)
            for i in range(120)
        ]

        bias = compute_bias(candles, find_swings(candles))

        assert bias.direction == "up"
        assert bias.score > 0.5

    def test_steady_downtrend_reads_down(self) -> None:
        candles = [
            _candle(i, open_=200 - i * 0.5, high=200.3 - i * 0.5, low=199.7 - i * 0.5, close=200 - i * 0.5)
            for i in range(120)
        ]

        bias = compute_bias(candles, find_swings(candles))

        assert bias.direction == "down"
        assert bias.score < -0.5

    def test_flat_series_reads_neutral(self) -> None:
        candles = [_flat(i, 100.0) for i in range(120)]

        bias = compute_bias(candles, find_swings(candles))

        assert bias.direction == "neutral"


class TestComputeLevels:
    def test_rejects_short_windows(self) -> None:
        with pytest.raises(LevelsComputationError):
            compute_levels([_flat(i, 100.0) for i in range(MIN_CANDLES - 1)], pivot_candles=[], interval="1h")

    def test_wave_produces_support_and_resistance_with_zones(self) -> None:
        candles = _wave(200)

        result = compute_levels(candles, pivot_candles=[], interval="1h")

        kinds = {level.kind for level in result.levels}
        assert kinds == {"support", "resistance"}
        assert result.pivots is None
        assert result.atr > 0.0
        assert result.zones, "strongest levels must produce zones"
        for zone in result.zones:
            assert zone.low < zone.level_price < zone.high
        # Wave peaks near 106 and troughs near 94 must appear as levels.
        prices = [level.price for level in result.levels]
        assert any(p > 104.0 for p in prices)
        assert any(p < 96.0 for p in prices)

    def test_zones_and_levels_serialize_consistently(self) -> None:
        candles = _wave(200)

        result = compute_levels(candles, pivot_candles=candles, interval="1h")

        for level in result.levels:
            assert level.first_touch <= level.last_touch
            assert level.touches >= 1
            assert level.strength >= level.touches
