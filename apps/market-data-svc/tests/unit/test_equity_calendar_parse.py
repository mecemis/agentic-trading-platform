"""Parsing the public earnings and dividend calendars.

The feed is accounting text, not data: a profit is "$0.73" and a loss is
"($0.01)". Stripping the dollar sign and calling float turns every loss into an
identically sized profit — a sign error that looks exactly like a number.

The other two traps are absences. Consensus is missing for roughly half the
rows and the session hint for about 40%, and both must survive as "not stated"
rather than being defaulted into something that reads as a fact.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from market_data_svc.equity_calendar.nasdaq import (
    SESSION_POST,
    SESSION_PRE,
    SESSION_UNKNOWN,
    parse_dividend_rows,
    parse_earnings_rows,
    parse_money,
    parse_us_date,
)

pytestmark = pytest.mark.unit

DAY = date(2026, 8, 20)


def _earnings(*rows: dict) -> dict:
    return {"data": {"rows": list(rows)}}


def _row(**over: object) -> dict:
    base = {
        "symbol": "WMT",
        "name": "Walmart Inc.",
        "time": "time-pre-market",
        "marketCap": "$909,608,447,417",
        "fiscalQuarterEnding": "Jul/2026",
        "epsForecast": "$0.73",
        "noOfEsts": "13",
        "lastYearEPS": "$0.68",
        "lastYearRptDt": "8/21/2025",
    }
    base.update(over)
    return base


def test_a_loss_stays_a_loss() -> None:
    assert parse_money("($0.01)") == Decimal("-0.01")
    assert parse_money("$0.73") == Decimal("0.73")
    assert parse_money("$909,608,447,417") == Decimal("909608447417")


def test_absent_money_is_absent_rather_than_zero() -> None:
    # A company nobody covers must not read as one expected to earn nothing.
    for blank in ("", None, "N/A", "-", "--"):
        assert parse_money(blank) is None


def test_unparseable_money_is_dropped_rather_than_guessed() -> None:
    assert parse_money("see filing") is None


def test_dates_come_in_us_order() -> None:
    assert parse_us_date("8/21/2025") == date(2025, 8, 21)
    assert parse_us_date("") is None
    assert parse_us_date("21-08-2025") is None


def test_the_session_is_read_from_the_feeds_own_vocabulary() -> None:
    pre = parse_earnings_rows(_earnings(_row(time="time-pre-market")), report_date=DAY)[0]
    post = parse_earnings_rows(_earnings(_row(time="time-after-hours")), report_date=DAY)[0]
    assert (pre.session, post.session) == (SESSION_PRE, SESSION_POST)


def test_a_missing_session_is_unknown_not_assumed() -> None:
    """Whether a company reports before the open or after the close is the most
    tradeable fact on the row; the feed omits it for ~40% of rows and guessing
    would be inventing it."""
    events = parse_earnings_rows(_earnings(_row(time="time-not-supplied")), report_date=DAY)
    assert events[0].session == SESSION_UNKNOWN
    unstated = parse_earnings_rows(_earnings(_row(time="")), report_date=DAY)
    assert unstated[0].session == SESSION_UNKNOWN


def test_a_full_row_carries_the_estimate_and_its_backing() -> None:
    (event,) = parse_earnings_rows(_earnings(_row()), report_date=DAY)
    assert event.symbol == "WMT"
    assert event.report_date == DAY
    assert event.eps_forecast == Decimal("0.73")
    # How many analysts stand behind the number decides how much it is worth.
    assert event.estimate_count == 13
    assert event.last_year_eps == Decimal("0.68")
    assert event.last_year_report_date == date(2025, 8, 21)


def test_a_row_without_a_usable_ticker_is_dropped() -> None:
    rows = _earnings(_row(symbol=""), _row(symbol="BRK.B"), _row(symbol="WMT"))
    assert [e.symbol for e in parse_earnings_rows(rows, report_date=DAY)] == ["WMT"]


def test_dividends_key_on_the_ex_date() -> None:
    payload = {
        "data": {
            "rows": [
                {
                    "symbol": "AMGN",
                    "companyName": "Amgen Inc. Common Stock",
                    "dividend_Ex_Date": "8/21/2026",
                    "payment_Date": "9/11/2026",
                    "record_Date": "8/21/2026",
                    "announcement_Date": "7/30/2026",
                    "dividend_Rate": 2.52,
                    "indicated_Annual_Dividend": 10.08,
                }
            ]
        }
    }
    (event,) = parse_dividend_rows(payload)
    assert event.symbol == "AMGN"
    assert event.ex_date == date(2026, 8, 21)
    assert event.payment_date == date(2026, 9, 11)
    assert event.dividend_rate == Decimal("2.52")


def test_a_dividend_without_an_ex_date_is_dropped() -> None:
    # Every question the screen asks is asked of the ex-date; a row without one
    # has no key and no meaning.
    payload = {"data": {"rows": [{"symbol": "AMGN", "dividend_Ex_Date": "", "payment_Date": "9/11/2026"}]}}
    assert parse_dividend_rows(payload) == []


def test_the_dividend_feeds_alternate_nesting_is_read_too() -> None:
    payload = {"data": {"calendar": {"rows": [{"symbol": "ARKO", "dividend_Ex_Date": "8/20/2026"}]}}}
    assert [e.symbol for e in parse_dividend_rows(payload)] == ["ARKO"]
