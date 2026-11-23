"""Borsa İstanbul trades a session on a clock of its own.

Before this it fell through to the always-open calendar, which has two
consequences and both are wrong in the same direction: a Saturday price is
called fresh, and a Friday close is then aged against wall-clock time as though
the market had been open all weekend.

It is deliberately NOT folded into ``EQUITY_EXCHANGES``. That set means "trades
NYSE sessions", and BIST is an equity market that is not a US one — folding it in
would give Turkish shares New York hours, which is a different wrong answer.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from platform_models import EQUITY_EXCHANGES, SESSION_EXCHANGES, get_calendar

pytestmark = pytest.mark.unit

ISTANBUL_OFFSET_HOURS = 3


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def test_bist_is_its_own_venue_not_a_us_one() -> None:
    """Folding it into EQUITY_EXCHANGES would give it NYSE hours."""
    assert "bist" in SESSION_EXCHANGES
    assert "bist" not in EQUITY_EXCHANGES


def test_crypto_is_untouched() -> None:
    """Decision D5: a crypto venue must never gain session gaps by accident."""
    calendar = get_calendar("binance")

    assert calendar.is_open(_utc(2026, 9, 12, 3)) is True


def test_the_session_is_istanbul_hours_not_utc() -> None:
    """10:00-18:10 local. 07:00 UTC is 10:00 in Istanbul; 06:00 UTC is not."""
    calendar = get_calendar("bist")

    assert calendar.is_open(_utc(2026, 9, 8, 4)) is False
    assert calendar.is_open(_utc(2026, 9, 8, 7, 5)) is True
    assert calendar.is_open(_utc(2026, 9, 8, 12)) is True
    assert calendar.is_open(_utc(2026, 9, 8, 16)) is False


def test_the_weekend_is_closed() -> None:
    calendar = get_calendar("bist")

    # 2026-09-12 is a Saturday, 2026-09-13 a Sunday.
    assert calendar.is_open(_utc(2026, 9, 12, 12)) is False
    assert calendar.is_open(_utc(2026, 9, 13, 12)) is False
    assert calendar.session_on(date(2026, 9, 12)) is None


def test_a_weekend_read_ages_against_fridays_close() -> None:
    """This is the whole point: without it a Saturday would demand wall-clock
    fresh data from a market that has been shut for two days."""
    calendar = get_calendar("bist")

    closed_at = calendar.previous_session_close(_utc(2026, 9, 12, 12))

    assert closed_at.date() == date(2026, 9, 11)
    assert closed_at.astimezone(UTC).hour == 18 - ISTANBUL_OFFSET_HOURS


def test_mid_session_the_previous_close_is_yesterdays() -> None:
    """During Tuesday's session, the last COMPLETED session is Monday's."""
    calendar = get_calendar("bist")

    closed_at = calendar.previous_session_close(_utc(2026, 9, 8, 12))

    assert closed_at.date() == date(2026, 9, 7)


def test_after_the_close_the_previous_close_is_todays() -> None:
    calendar = get_calendar("bist")

    closed_at = calendar.previous_session_close(_utc(2026, 9, 8, 16))

    assert closed_at.date() == date(2026, 9, 8)


def test_the_next_open_skips_the_weekend() -> None:
    calendar = get_calendar("bist")

    opens_at = calendar.next_session_open(_utc(2026, 9, 12, 12))

    assert opens_at.date() == date(2026, 9, 14)
