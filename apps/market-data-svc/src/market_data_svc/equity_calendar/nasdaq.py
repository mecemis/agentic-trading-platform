"""Nasdaq's public earnings and dividend calendars.

Free and keyless, the same source the equity universe already comes from. Two
endpoints, one date at a time:

* ``/api/calendar/earnings?date=`` — who reports, when in the session, the
  consensus EPS and how many estimates stand behind it.
* ``/api/calendar/dividends?date=`` — ex, record and payment dates with the rate.

What the feed does NOT give, and what the screen must therefore say out loud:

* **Consensus is missing for roughly half the names.** Across six sample days,
  93 of 210 earnings rows had no ``epsForecast`` at all — small caps mostly. A
  blank must render as "no estimate", never as a number-shaped gap that reads
  like zero.
* **The session hint is often absent.** 82 of those 210 rows said
  ``time-not-supplied``: neither before the open nor after the close. Guessing
  would be inventing the single most tradeable fact on the row.
* **The forward horizon is short.** Three weeks out is well populated; five
  weeks out is nearly empty. This is an agenda for the coming weeks, not a
  quarterly planner, and pretending otherwise would show an empty screen as
  though nothing were scheduled.

Money arrives as accounting text — ``$0.73`` for a profit and ``($0.01)`` for a
loss. Stripping the ``$`` and calling ``float`` turns every loss into a profit
of the same size, which is a sign error that looks like data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from platform_observability import get_logger

logger = get_logger(__name__)

NASDAQ_API = "https://api.nasdaq.com"

#: Nasdaq's public API refuses a bare client. The universe ingester already
#: presents a browser UA to the same host for the same reason.
BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

#: When in the session the company reports. ``unknown`` is a real answer here,
#: not a fallback: the feed leaves it out for ~40% of rows.
SESSION_PRE = "pre"
SESSION_POST = "post"
SESSION_UNKNOWN = "unknown"

_TIME_CODES = {
    "time-pre-market": SESSION_PRE,
    "time-after-hours": SESSION_POST,
    "time-not-supplied": SESSION_UNKNOWN,
}

_TICKER_RE = re.compile(r"^[A-Z0-9]{1,6}$")


@dataclass(frozen=True, slots=True)
class EarningsEvent:
    """One scheduled report."""

    symbol: str
    report_date: date
    session: str
    name: str | None = None
    fiscal_quarter_ending: str | None = None
    eps_forecast: Decimal | None = None
    estimate_count: int | None = None
    last_year_eps: Decimal | None = None
    last_year_report_date: date | None = None
    market_cap: Decimal | None = None


@dataclass(frozen=True, slots=True)
class DividendEvent:
    """One dividend, keyed by the date it starts trading without it."""

    symbol: str
    ex_date: date
    name: str | None = None
    record_date: date | None = None
    payment_date: date | None = None
    announcement_date: date | None = None
    dividend_rate: Decimal | None = None
    indicated_annual_dividend: Decimal | None = None


def parse_money(raw: Any) -> Decimal | None:
    """``"$0.73"`` -> 0.73, ``"($0.01)"`` -> -0.01, blank -> None.

    Parentheses are accounting notation for a negative. Dropping them silently
    converts a loss into an identically sized profit.
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if text in ("", "N/A", "-", "--"):
        return None
    negative = text.startswith("(") and text.endswith(")")
    cleaned = text.strip("()").replace("$", "").replace(",", "").strip()
    if cleaned == "":
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    return -value if negative else value


def parse_us_date(raw: Any) -> date | None:
    """``"8/21/2025"`` -> date. Blank and unparseable both mean "not stated"."""
    if raw is None:
        return None
    text = str(raw).strip()
    if text in ("", "N/A", "-"):
        return None
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _int_or_none(raw: Any) -> int | None:
    text = str(raw or "").strip().replace(",", "")
    if not text.isdigit():
        return None
    return int(text)


def _symbol(raw: Any) -> str | None:
    symbol = str(raw or "").strip().upper()
    return symbol if _TICKER_RE.fullmatch(symbol) else None


def _rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Both calendars nest their rows, and not identically."""
    data = payload.get("data") or {}
    rows = data.get("rows")
    if rows is None:
        rows = (data.get("calendar") or {}).get("rows")
    return list(rows or [])


def parse_earnings_rows(payload: dict[str, Any], *, report_date: date) -> list[EarningsEvent]:
    """Earnings payload -> events. Rows without a usable ticker are dropped."""
    events: list[EarningsEvent] = []
    for row in _rows(payload):
        symbol = _symbol(row.get("symbol"))
        if symbol is None:
            continue
        events.append(
            EarningsEvent(
                symbol=symbol,
                report_date=report_date,
                session=_TIME_CODES.get(str(row.get("time") or ""), SESSION_UNKNOWN),
                name=(str(row.get("name")).strip() or None) if row.get("name") else None,
                fiscal_quarter_ending=(str(row.get("fiscalQuarterEnding")).strip() or None)
                if row.get("fiscalQuarterEnding")
                else None,
                eps_forecast=parse_money(row.get("epsForecast")),
                estimate_count=_int_or_none(row.get("noOfEsts")),
                last_year_eps=parse_money(row.get("lastYearEPS")),
                last_year_report_date=parse_us_date(row.get("lastYearRptDt")),
                market_cap=parse_money(row.get("marketCap")),
            )
        )
    return events


def parse_dividend_rows(payload: dict[str, Any]) -> list[DividendEvent]:
    """Dividend payload -> events. A row without an ex-date has no key and is
    dropped: every downstream question ("what goes ex this week") is asked of
    that date."""
    events: list[DividendEvent] = []
    for row in _rows(payload):
        symbol = _symbol(row.get("symbol"))
        ex_date = parse_us_date(row.get("dividend_Ex_Date"))
        if symbol is None or ex_date is None:
            continue
        events.append(
            DividendEvent(
                symbol=symbol,
                ex_date=ex_date,
                name=(str(row.get("companyName")).strip() or None) if row.get("companyName") else None,
                record_date=parse_us_date(row.get("record_Date")),
                payment_date=parse_us_date(row.get("payment_Date")),
                announcement_date=parse_us_date(row.get("announcement_Date")),
                dividend_rate=parse_money(row.get("dividend_Rate")),
                indicated_annual_dividend=parse_money(row.get("indicated_Annual_Dividend")),
            )
        )
    return events


async def fetch_earnings(client: httpx.AsyncClient, *, day: date) -> list[EarningsEvent]:
    resp = await client.get("/api/calendar/earnings", params={"date": day.isoformat()})
    resp.raise_for_status()
    return parse_earnings_rows(resp.json(), report_date=day)


async def fetch_dividends(client: httpx.AsyncClient, *, day: date) -> list[DividendEvent]:
    resp = await client.get("/api/calendar/dividends", params={"date": day.isoformat()})
    resp.raise_for_status()
    return parse_dividend_rows(resp.json())
