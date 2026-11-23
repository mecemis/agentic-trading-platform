"""Tests for trading-session calendars (E0.1/E0.2 of the US-equities lane)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from platform_models.market_calendar import (
    EQUITY_EXCHANGES,
    AlwaysOpenCalendar,
    NyseCalendar,
    TradingSession,
    get_calendar,
    session_aware_staleness,
)


@pytest.mark.unit
class TestGetCalendar:
    def test_alpaca_maps_to_nyse(self) -> None:
        assert isinstance(get_calendar("alpaca"), NyseCalendar)

    def test_crypto_and_unknown_exchanges_are_always_open(self) -> None:
        for exchange in ("binance", "binance_spot", "mock", "never-heard-of-it"):
            assert isinstance(get_calendar(exchange), AlwaysOpenCalendar)

    def test_equity_exchange_registry(self) -> None:
        assert "alpaca" in EQUITY_EXCHANGES


@pytest.mark.unit
class TestAlwaysOpenCalendar:
    def setup_method(self) -> None:
        self.cal = AlwaysOpenCalendar()

    def test_every_day_is_a_trading_day(self) -> None:
        assert self.cal.is_trading_day(date(2026, 7, 12))  # a Sunday
        assert self.cal.is_trading_day(date(2026, 12, 25))  # Christmas

    def test_session_spans_the_whole_utc_day(self) -> None:
        session = self.cal.session_on(date(2026, 7, 13))
        assert session == TradingSession(
            trading_date=date(2026, 7, 13),
            open_at=datetime(2026, 7, 13, 0, 0, tzinfo=UTC),
            close_at=datetime(2026, 7, 14, 0, 0, tzinfo=UTC),
            is_early_close=False,
        )

    def test_always_open_and_freshness_anchors_are_now(self) -> None:
        at = datetime(2026, 7, 12, 3, 0, tzinfo=UTC)
        assert self.cal.is_open(at)
        assert self.cal.previous_session_close(at) == at
        assert self.cal.next_session_open(at) == at

    def test_naive_datetime_rejected(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            self.cal.is_open(datetime(2026, 7, 13, 12, 0))


@pytest.mark.unit
class TestNyseTradingDays:
    def setup_method(self) -> None:
        self.cal = NyseCalendar()

    def test_regular_weekday_is_open(self) -> None:
        assert self.cal.is_trading_day(date(2026, 7, 13))  # Monday

    def test_weekends_are_closed(self) -> None:
        assert not self.cal.is_trading_day(date(2026, 7, 11))  # Saturday
        assert not self.cal.is_trading_day(date(2026, 7, 12))  # Sunday

    @pytest.mark.parametrize(
        "holiday",
        [
            date(2026, 1, 1),  # New Year's Day (Thursday)
            date(2026, 1, 19),  # MLK Day
            date(2026, 2, 16),  # Washington's Birthday
            date(2026, 4, 3),  # Good Friday (Easter 2026-04-05)
            date(2026, 5, 25),  # Memorial Day
            date(2026, 6, 19),  # Juneteenth (Friday)
            date(2026, 7, 3),  # Independence Day observed (Jul 4 is Saturday)
            date(2026, 9, 7),  # Labor Day
            date(2026, 11, 26),  # Thanksgiving
            date(2026, 12, 25),  # Christmas (Friday)
            date(2024, 3, 29),  # Good Friday 2024 (Easter 2024-03-31)
            date(2025, 4, 18),  # Good Friday 2025 (Easter 2025-04-20)
            date(2016, 3, 25),  # Good Friday 2016 (Easter 2016-03-27)
            date(2021, 12, 24),  # Christmas 2021 observed Friday (Dec 25 Saturday)
            date(2021, 7, 5),  # Independence Day 2021 observed Monday (Jul 4 Sunday)
            date(2023, 1, 2),  # New Year's 2023 observed Monday (Jan 1 Sunday)
        ],
    )
    def test_known_holidays_closed(self, holiday: date) -> None:
        assert not self.cal.is_trading_day(holiday)

    def test_new_years_on_saturday_is_not_observed(self) -> None:
        # Jan 1 2022 was a Saturday: NYSE did NOT close Friday 2021-12-31.
        assert self.cal.is_trading_day(date(2021, 12, 31))

    def test_juneteenth_not_observed_before_2022(self) -> None:
        # Federal holiday signed June 2021, but NYSE traded 2021-06-18.
        assert self.cal.is_trading_day(date(2021, 6, 18))
        # First NYSE observation: 2022-06-20 (Juneteenth fell on Sunday).
        assert not self.cal.is_trading_day(date(2022, 6, 20))

    @pytest.mark.parametrize(
        "closure",
        [
            date(2018, 12, 5),  # G.H.W. Bush day of mourning
            date(2025, 1, 9),  # J. Carter day of mourning
        ],
    )
    def test_special_closures(self, closure: date) -> None:
        assert not self.cal.is_trading_day(closure)


@pytest.mark.unit
class TestNyseSessions:
    def setup_method(self) -> None:
        self.cal = NyseCalendar()

    def test_winter_session_is_est(self) -> None:
        session = self.cal.session_on(date(2026, 1, 15))
        assert session is not None
        assert session.open_at == datetime(2026, 1, 15, 14, 30, tzinfo=UTC)
        assert session.close_at == datetime(2026, 1, 15, 21, 0, tzinfo=UTC)
        assert not session.is_early_close

    def test_summer_session_is_edt(self) -> None:
        session = self.cal.session_on(date(2026, 7, 15))
        assert session is not None
        assert session.open_at == datetime(2026, 7, 15, 13, 30, tzinfo=UTC)
        assert session.close_at == datetime(2026, 7, 15, 20, 0, tzinfo=UTC)

    def test_holiday_has_no_session(self) -> None:
        assert self.cal.session_on(date(2026, 12, 25)) is None

    @pytest.mark.parametrize(
        "early_close_day",
        [
            date(2026, 11, 27),  # day after Thanksgiving
            date(2024, 12, 24),  # Christmas Eve (Dec 25 Wednesday)
            date(2025, 7, 3),  # July 3 (Jul 4 Friday)
            date(2024, 7, 3),  # July 3 (Jul 4 Thursday)
        ],
    )
    def test_early_close_at_1pm_eastern(self, early_close_day: date) -> None:
        session = self.cal.session_on(early_close_day)
        assert session is not None
        assert session.is_early_close
        local_close = session.close_at.astimezone(session.open_at.tzinfo)
        # 13:00 ET is 17:00/18:00 UTC depending on DST; check via duration.
        assert (session.close_at - session.open_at).total_seconds() == 3.5 * 3600
        assert local_close.tzinfo is not None

    def test_no_early_close_when_observed_holiday_covers_it(self) -> None:
        # 2026-07-03 is the observed Independence Day: full closure, not a half day.
        assert self.cal.session_on(date(2026, 7, 3)) is None
        # 2021-12-24 is the observed Christmas: full closure.
        assert self.cal.session_on(date(2021, 12, 24)) is None

    def test_regular_friday_is_not_early_close(self) -> None:
        session = self.cal.session_on(date(2026, 7, 10))
        assert session is not None
        assert not session.is_early_close


@pytest.mark.unit
class TestNyseIsOpen:
    def setup_method(self) -> None:
        self.cal = NyseCalendar()

    def test_open_boundary_inclusive_close_exclusive(self) -> None:
        assert self.cal.is_open(datetime(2026, 7, 15, 13, 30, tzinfo=UTC))
        assert self.cal.is_open(datetime(2026, 7, 15, 19, 59, tzinfo=UTC))
        assert not self.cal.is_open(datetime(2026, 7, 15, 20, 0, tzinfo=UTC))
        assert not self.cal.is_open(datetime(2026, 7, 15, 13, 29, tzinfo=UTC))

    def test_closed_on_weekend_and_holiday(self) -> None:
        assert not self.cal.is_open(datetime(2026, 7, 12, 15, 0, tzinfo=UTC))  # Sunday
        assert not self.cal.is_open(datetime(2026, 12, 25, 15, 0, tzinfo=UTC))  # Christmas

    def test_naive_datetime_rejected(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            self.cal.is_open(datetime(2026, 7, 15, 15, 0))


@pytest.mark.unit
class TestNyseFreshnessAnchors:
    """previous_session_close / next_session_open drive freshness budgets."""

    def setup_method(self) -> None:
        self.cal = NyseCalendar()

    def test_during_session_previous_close_is_now(self) -> None:
        at = datetime(2026, 7, 15, 15, 0, tzinfo=UTC)
        assert self.cal.previous_session_close(at) == at

    def test_after_close_anchors_to_same_day_close(self) -> None:
        at = datetime(2026, 7, 15, 22, 0, tzinfo=UTC)
        assert self.cal.previous_session_close(at) == datetime(2026, 7, 15, 20, 0, tzinfo=UTC)

    def test_weekend_anchors_to_friday_close(self) -> None:
        at = datetime(2026, 7, 12, 12, 0, tzinfo=UTC)  # Sunday noon UTC
        assert self.cal.previous_session_close(at) == datetime(2026, 7, 10, 20, 0, tzinfo=UTC)

    def test_premarket_monday_anchors_to_friday_close(self) -> None:
        at = datetime(2026, 7, 13, 12, 0, tzinfo=UTC)  # Monday 08:00 ET
        assert self.cal.previous_session_close(at) == datetime(2026, 7, 10, 20, 0, tzinfo=UTC)

    def test_walks_across_holiday_weekend(self) -> None:
        # Saturday 2026-09-05; Monday 2026-09-07 is Labor Day.
        at = datetime(2026, 9, 5, 12, 0, tzinfo=UTC)
        assert self.cal.previous_session_close(at) == datetime(2026, 9, 4, 20, 0, tzinfo=UTC)
        # And next open skips Labor Day to Tuesday 2026-09-08.
        assert self.cal.next_session_open(at) == datetime(2026, 9, 8, 13, 30, tzinfo=UTC)

    def test_early_close_anchor(self) -> None:
        # Evening of the day after Thanksgiving 2026: close was 13:00 ET = 18:00 UTC.
        at = datetime(2026, 11, 27, 22, 0, tzinfo=UTC)
        assert self.cal.previous_session_close(at) == datetime(2026, 11, 27, 18, 0, tzinfo=UTC)

    def test_next_open_during_session_is_now(self) -> None:
        at = datetime(2026, 7, 15, 15, 0, tzinfo=UTC)
        assert self.cal.next_session_open(at) == at

    def test_next_open_premarket_is_same_day_open(self) -> None:
        at = datetime(2026, 7, 15, 12, 0, tzinfo=UTC)
        assert self.cal.next_session_open(at) == datetime(2026, 7, 15, 13, 30, tzinfo=UTC)

    def test_next_open_friday_evening_is_monday(self) -> None:
        at = datetime(2026, 7, 10, 22, 0, tzinfo=UTC)
        assert self.cal.next_session_open(at) == datetime(2026, 7, 13, 13, 30, tzinfo=UTC)


@pytest.mark.unit
class TestSessionAwareStaleness:
    """E1.6: staleness must not accrue while a session-gapped market is closed."""

    def test_crypto_is_plain_wall_clock_staleness(self) -> None:
        now = datetime(2026, 7, 11, 15, 0, tzinfo=UTC)  # Saturday — irrelevant for 24/7
        last = datetime(2026, 7, 11, 14, 0, tzinfo=UTC)
        assert session_aware_staleness("binance", last, now).total_seconds() == 3600.0

    def test_equity_data_at_friday_close_is_age_zero_on_saturday(self) -> None:
        saturday = datetime(2026, 7, 11, 15, 0, tzinfo=UTC)
        friday_close = datetime(2026, 7, 10, 20, 0, tzinfo=UTC)
        assert session_aware_staleness("alpaca", friday_close, saturday).total_seconds() == 0.0

    def test_equity_gap_measured_to_previous_close_not_now(self) -> None:
        saturday = datetime(2026, 7, 11, 15, 0, tzinfo=UTC)
        mid_friday = datetime(2026, 7, 10, 18, 0, tzinfo=UTC)
        # 2h behind the close — NOT the 21h of wall clock that elapsed.
        assert session_aware_staleness("alpaca", mid_friday, saturday).total_seconds() == 2 * 3600.0

    def test_equity_in_session_reference_is_now(self) -> None:
        monday_rth = datetime(2026, 7, 13, 15, 0, tzinfo=UTC)
        last = datetime(2026, 7, 13, 14, 30, tzinfo=UTC)
        assert session_aware_staleness("alpaca", last, monday_rth).total_seconds() == 1800.0

    def test_never_negative(self) -> None:
        saturday = datetime(2026, 7, 11, 15, 0, tzinfo=UTC)
        # A daily bar's session close can postdate... data newer than the
        # reference clamps to zero rather than going negative.
        newer_than_close = datetime(2026, 7, 10, 23, 0, tzinfo=UTC)
        assert session_aware_staleness("alpaca", newer_than_close, saturday).total_seconds() == 0.0
