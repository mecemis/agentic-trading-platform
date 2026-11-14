"""Trading-session calendars for multi-asset support.

Crypto venues trade 24/7; US equities trade NYSE regular sessions
(09:30-16:00 America/New_York) with holidays, early closes, and
occasional special closures. All session arithmetic is timezone-aware;
sessions are returned in UTC. Standard library only (``zoneinfo`` +
computed holiday rules) — no external calendar dependency.

Callers always pass time in explicitly; this module never reads the
system clock (direct clock reads are banned platform-wide — obtain the
current time via ``platform_config.get_clock()`` at the call site).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from typing import Protocol
from zoneinfo import ZoneInfo

# Venues that trade NYSE equity sessions. Everything else (binance,
# binance_spot, mock, ...) is treated as 24/7 — see roadmap decision D5.
EQUITY_EXCHANGES: frozenset[str] = frozenset({"alpaca"})

# Venues whose `1d` bars are STORED rather than aggregated from 1h.
#
# Deliberately separate from EQUITY_EXCHANGES, which means "trades NYSE
# sessions". Borsa Istanbul stores daily bars and does not trade NYSE hours, so
# folding it into the set above would serve its charts correctly and then gate
# it on the wrong market's clock. Two facts, two sets.
NATIVE_DAILY_EXCHANGES: frozenset[str] = EQUITY_EXCHANGES | {"bist"}

# Venues that trade a session on a clock of their own — neither NYSE nor 24/7.
# Borsa Istanbul is the first: without this it fell through to the always-open
# calendar, which would call every Saturday's stale price fresh and then age a
# Friday close against wall-clock time.
SESSION_EXCHANGES: frozenset[str] = frozenset({"bist"})

# Walking more than this many days without finding a trading session is
# impossible on any real calendar; treat it as a programming error.
_MAX_WALK_DAYS = 30

_NY_TZ = ZoneInfo("America/New_York")
_ISTANBUL_TZ = ZoneInfo("Europe/Istanbul")
# Continuous session; the closing auction runs to 18:10.
_BIST_OPEN = time(10, 0)
_BIST_CLOSE = time(18, 10)
_REGULAR_OPEN = time(9, 30)
_REGULAR_CLOSE = time(16, 0)
_EARLY_CLOSE = time(13, 0)

_MONDAY, _TUESDAY, _WEDNESDAY, _THURSDAY, _FRIDAY, _SATURDAY, _SUNDAY = range(7)

# One-off full closures within our data horizon (backfill starts 2016):
# national days of mourning for presidents G.H.W. Bush and J. Carter.
_SPECIAL_CLOSURES: frozenset[date] = frozenset(
    {
        date(2018, 12, 5),
        date(2025, 1, 9),
    }
)

# NYSE first observed Juneteenth in 2022 (it was NOT a market holiday in
# 2021 even though the federal holiday was signed that June).
_JUNETEENTH_FIRST_YEAR = 2022


@dataclass(frozen=True)
class TradingSession:
    """One venue trading session, with open/close instants in UTC."""

    trading_date: date
    open_at: datetime
    close_at: datetime
    is_early_close: bool = False


class MarketCalendar(Protocol):
    """Session calendar for a trading venue.

    All ``datetime`` arguments must be timezone-aware; implementations
    raise ``ValueError`` on naive input (fail fast at the boundary).
    """

    def is_trading_day(self, on: date) -> bool: ...

    def session_on(self, on: date) -> TradingSession | None: ...

    def is_open(self, at: datetime) -> bool: ...

    def previous_session_close(self, at: datetime) -> datetime: ...

    def next_session_open(self, at: datetime) -> datetime: ...


class AlwaysOpenCalendar:
    """24/7 venue (crypto): every instant is inside a session."""

    def is_trading_day(self, on: date) -> bool:
        return True

    def session_on(self, on: date) -> TradingSession | None:
        open_at = datetime.combine(on, time(0, 0), tzinfo=ZoneInfo("UTC"))
        return TradingSession(
            trading_date=on,
            open_at=open_at,
            close_at=open_at + timedelta(days=1),
            is_early_close=False,
        )

    def is_open(self, at: datetime) -> bool:
        _require_aware(at)
        return True

    def previous_session_close(self, at: datetime) -> datetime:
        """A continuous market is 'as fresh as now' — returns *at*."""
        _require_aware(at)
        return at

    def next_session_open(self, at: datetime) -> datetime:
        _require_aware(at)
        return at


class NyseCalendar:
    """NYSE regular sessions: 09:30–16:00 America/New_York.

    Holiday rules are computed (not tabulated) so the calendar covers the
    whole 2016+ backfill horizon and future years without maintenance:

    * New Year's Day (Sun→Mon observed; **Saturday not observed** — e.g.
      2021-12-31 was a full trading day)
    * Martin Luther King Jr. Day (3rd Monday of January)
    * Washington's Birthday (3rd Monday of February)
    * Good Friday (2 days before Easter Sunday, Gregorian computus)
    * Memorial Day (last Monday of May)
    * Juneteenth (June 19, observed by NYSE from 2022; Sat→Fri, Sun→Mon)
    * Independence Day (July 4; Sat→Fri, Sun→Mon)
    * Labor Day (1st Monday of September)
    * Thanksgiving (4th Thursday of November)
    * Christmas (December 25; Sat→Fri, Sun→Mon)

    Early closes (13:00 ET): the day after Thanksgiving; July 3 when
    July 4 falls Tue–Fri; December 24 when December 25 falls Tue–Fri.
    """

    def is_trading_day(self, on: date) -> bool:
        if on.weekday() >= _SATURDAY:
            return False
        if on in _SPECIAL_CLOSURES:
            return False
        return on not in _nyse_holidays(on.year)

    def session_on(self, on: date) -> TradingSession | None:
        if not self.is_trading_day(on):
            return None
        early = on in _nyse_early_closes(on.year)
        close_local = _EARLY_CLOSE if early else _REGULAR_CLOSE
        return TradingSession(
            trading_date=on,
            open_at=datetime.combine(on, _REGULAR_OPEN, tzinfo=_NY_TZ).astimezone(ZoneInfo("UTC")),
            close_at=datetime.combine(on, close_local, tzinfo=_NY_TZ).astimezone(ZoneInfo("UTC")),
            is_early_close=early,
        )

    def is_open(self, at: datetime) -> bool:
        _require_aware(at)
        session = self.session_on(at.astimezone(_NY_TZ).date())
        if session is None:
            return False
        return session.open_at <= at < session.close_at

    def previous_session_close(self, at: datetime) -> datetime:
        """Latest instant at or before *at* when the market was open.

        Inside a session this is *at* itself; otherwise the close of the
        most recent completed session. This is the anchor for
        session-aware data-freshness budgets.
        """
        _require_aware(at)
        local_date = at.astimezone(_NY_TZ).date()
        session = self.session_on(local_date)
        if session is not None:
            if session.open_at <= at < session.close_at:
                return at
            if at >= session.close_at:
                return session.close_at
        for days_back in range(1, _MAX_WALK_DAYS + 1):
            previous = self.session_on(local_date - timedelta(days=days_back))
            if previous is not None:
                return previous.close_at
        raise RuntimeError(f"no NYSE session found within {_MAX_WALK_DAYS} days before {at.isoformat()}")

    def next_session_open(self, at: datetime) -> datetime:
        """Earliest instant at or after *at* when the market is open."""
        _require_aware(at)
        local_date = at.astimezone(_NY_TZ).date()
        session = self.session_on(local_date)
        if session is not None:
            if at < session.open_at:
                return session.open_at
            if at < session.close_at:
                return at
        for days_forward in range(1, _MAX_WALK_DAYS + 1):
            upcoming = self.session_on(local_date + timedelta(days=days_forward))
            if upcoming is not None:
                return upcoming.open_at
        raise RuntimeError(f"no NYSE session found within {_MAX_WALK_DAYS} days after {at.isoformat()}")


class BorsaIstanbulCalendar:
    """Borsa Istanbul continuous session: 10:00-18:10 Europe/Istanbul.

    Weekends only. Turkish public holidays are NOT modelled, and that is a
    deliberate limitation rather than an oversight: the two religious holidays
    move with the lunar calendar and would need a table maintained by hand every
    year, which is exactly the kind of thing that silently rots. The cost of
    omitting them is that a handful of days a year are treated as tradable when
    they were not — which makes a freshness check slightly STRICTER than
    reality, never looser. A row may look stale on a holiday; it can never look
    fresh when it is not.
    """

    def is_trading_day(self, on: date) -> bool:
        return on.weekday() not in (_SATURDAY, _SUNDAY)

    def session_on(self, on: date) -> TradingSession | None:
        if not self.is_trading_day(on):
            return None
        return TradingSession(
            trading_date=on,
            open_at=datetime.combine(on, _BIST_OPEN, tzinfo=_ISTANBUL_TZ),
            close_at=datetime.combine(on, _BIST_CLOSE, tzinfo=_ISTANBUL_TZ),
            is_early_close=False,
        )

    def is_open(self, at: datetime) -> bool:
        _require_aware(at)
        session = self.session_on(at.astimezone(_ISTANBUL_TZ).date())
        return session is not None and session.open_at <= at < session.close_at

    def previous_session_close(self, at: datetime) -> datetime:
        _require_aware(at)
        local_date = at.astimezone(_ISTANBUL_TZ).date()
        session = self.session_on(local_date)
        if session is not None and at >= session.close_at:
            return session.close_at
        for days_back in range(1, _MAX_WALK_DAYS + 1):
            previous = self.session_on(local_date - timedelta(days=days_back))
            if previous is not None:
                return previous.close_at
        raise RuntimeError(f"no BIST session found within {_MAX_WALK_DAYS} days before {at.isoformat()}")

    def next_session_open(self, at: datetime) -> datetime:
        _require_aware(at)
        local_date = at.astimezone(_ISTANBUL_TZ).date()
        session = self.session_on(local_date)
        if session is not None:
            if at < session.open_at:
                return session.open_at
            if at < session.close_at:
                return at
        for days_forward in range(1, _MAX_WALK_DAYS + 1):
            upcoming = self.session_on(local_date + timedelta(days=days_forward))
            if upcoming is not None:
                return upcoming.open_at
        raise RuntimeError(f"no BIST session found within {_MAX_WALK_DAYS} days after {at.isoformat()}")


_ALWAYS_OPEN = AlwaysOpenCalendar()
_NYSE = NyseCalendar()
_BIST = BorsaIstanbulCalendar()


def get_calendar(exchange: str) -> MarketCalendar:
    """Return the session calendar for *exchange*.

    Equity venues (``EQUITY_EXCHANGES``) get the NYSE calendar, venues in
    ``SESSION_EXCHANGES`` get their own, and every other venue is 24/7
    (decision D5 — crypto exchanges must never gain session gaps by accident;
    session venues are added explicitly).
    """
    if exchange in EQUITY_EXCHANGES:
        return _NYSE
    if exchange in SESSION_EXCHANGES:
        return _BIST
    return _ALWAYS_OPEN


def session_aware_staleness(exchange: str, last_data_time: datetime, at: datetime) -> timedelta:
    """Age of *last_data_time* measured against the venue's last tradable instant.

    Freshness budgets must not accrue staleness while a session-gapped
    market is closed: equity data as fresh as the previous session close
    is age-zero on a Saturday, no matter how many wall-clock hours have
    passed. For 24/7 venues ``previous_session_close(at) == at``, so this
    degrades to plain wall-clock staleness. Never negative (data newer
    than the reference — e.g. an equity daily bar timestamped inside the
    just-closed session — clamps to zero).
    """
    reference = get_calendar(exchange).previous_session_close(at)
    return max(reference - last_data_time, timedelta(0))


# ------------------------------------------------------------------
# Holiday rule computation (module-level, cached per year)
# ------------------------------------------------------------------


@lru_cache(maxsize=64)
def _nyse_holidays(year: int) -> frozenset[date]:
    holidays: set[date] = set()

    new_years = date(year, 1, 1)
    if new_years.weekday() == _SUNDAY:
        holidays.add(date(year, 1, 2))
    elif new_years.weekday() != _SATURDAY:
        holidays.add(new_years)

    holidays.add(_nth_weekday(year, 1, _MONDAY, 3))  # MLK Day
    holidays.add(_nth_weekday(year, 2, _MONDAY, 3))  # Washington's Birthday
    holidays.add(_easter_sunday(year) - timedelta(days=2))  # Good Friday
    holidays.add(_last_weekday(year, 5, _MONDAY))  # Memorial Day

    if year >= _JUNETEENTH_FIRST_YEAR:
        holidays.add(_observed(date(year, 6, 19)))

    holidays.add(_observed(date(year, 7, 4)))  # Independence Day
    holidays.add(_nth_weekday(year, 9, _MONDAY, 1))  # Labor Day
    holidays.add(_nth_weekday(year, 11, _THURSDAY, 4))  # Thanksgiving
    holidays.add(_observed(date(year, 12, 25)))  # Christmas

    return frozenset(holidays)


@lru_cache(maxsize=64)
def _nyse_early_closes(year: int) -> frozenset[date]:
    early: set[date] = set()

    early.add(_nth_weekday(year, 11, _THURSDAY, 4) + timedelta(days=1))  # day after Thanksgiving

    if date(year, 7, 4).weekday() in (_TUESDAY, _WEDNESDAY, _THURSDAY, _FRIDAY):
        early.add(date(year, 7, 3))
    if date(year, 12, 25).weekday() in (_TUESDAY, _WEDNESDAY, _THURSDAY, _FRIDAY):
        early.add(date(year, 12, 24))

    return frozenset(early)


def _observed(holiday: date) -> date:
    """Saturday holidays observed Friday before; Sunday ones Monday after."""
    if holiday.weekday() == _SATURDAY:
        return holiday - timedelta(days=1)
    if holiday.weekday() == _SUNDAY:
        return holiday + timedelta(days=1)
    return holiday


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The *n*-th occurrence of *weekday* in the given month."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    """The last occurrence of *weekday* in the given month."""
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last = next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (Anonymous Gregorian / Meeus-Jones-Butcher)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741 — canonical computus variable
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _require_aware(at: datetime) -> None:
    if at.tzinfo is None or at.tzinfo.utcoffset(at) is None:
        raise ValueError("market calendar requires a timezone-aware datetime")
