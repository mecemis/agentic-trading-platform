"""Assembling trailing-twelve-month figures from SEC facts.

SEC reports flows as durations with an explicit start and end, and balances as
instants with only an end. That is more honest than the BIST source's cumulative
columns, and it moves the difficulty somewhere else: a single 10-Q contains the
same tag for the quarter AND for the year to date, and an annual figure may
arrive either as one 365-day duration or as four quarters that have to be found
and added.

The rules here:

**A duration is classified by its length, not by its ``fp`` label.** ``fp`` is
the filer's own fiscal-period tag and it is unreliable — the same archive
carries ``fy: 43646``. Length is arithmetic on two dates the filer had to get
right for the filing to balance.

**An annual duration wins over four quarters.** Summing quarters compounds four
roundings and four chances of a missing period; when the filer states the year,
that is the answer.

**Q4 does not exist.** A 10-Q reports its quarter and the year to date; the 10-K
reports the full year and nothing quarterly. So a four-quarter chain can never
close across a fiscal year boundary, and the first version of this module
returned a trailing figure for 393 of 3,604 companies because of it.

The way through is the arithmetic the BIST side already needed for its
cumulative columns, and SEC supplies both halves of it directly:

    LTM = YTD(this year, to period_end) + FY(last year) - YTD(last year, same length)

**Four quarters must be contiguous and complete.** Where the chain does close it
is used, but three quarters plus a gap is not a year with a hole in it — it is a
figure a quarter too small, which in an earnings yield reads as a company a
quarter as profitable as it is. So a partial set yields nothing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta

#: A duration this long is the fiscal year. The range is wide because fiscal
#: years end on a weekday for many filers, and a 52/53-week year is 364 or 371
#: days rather than 365.
ANNUAL_DAYS = (330, 400)

#: A duration this long is one quarter. 13 weeks is 91 days; the band covers
#: 52/53-week calendars and the odd stub.
QUARTER_DAYS = (80, 100)

#: How far a quarter's start may sit from the previous quarter's end before the
#: two are not contiguous. A weekday-aligned calendar leaves a day or two.
CONTIGUITY_SLACK_DAYS = 8

#: How far a prior-year window may sit from exactly one year back. A 52/53-week
#: calendar moves the same fiscal quarter by up to a week each year.
YEAR_BACK_SLACK_DAYS = 20

#: How much two year-to-date windows may differ in length and still be the same
#: point in the fiscal year.
LENGTH_SLACK_DAYS = 20


@dataclass(frozen=True)
class Duration:
    """One reported flow over an explicit window."""

    start: date
    end: date
    val: float

    @property
    def days(self) -> int:
        return (self.end - self.start).days


def _is_annual(window: Duration) -> bool:
    return ANNUAL_DAYS[0] <= window.days <= ANNUAL_DAYS[1]


def _is_quarter(window: Duration) -> bool:
    return QUARTER_DAYS[0] <= window.days <= QUARTER_DAYS[1]


def _from_year_to_date(all_windows: list[Duration], *, period_end: date) -> float | None:
    """``YTD + prior FY - prior YTD``, the only route across a year boundary.

    The year-to-date window is the LONGEST one ending at ``period_end``: a 10-Q
    carries both its quarter and the cumulative figure, and the cumulative one is
    the longer. The prior fiscal year is the annual window ending just before
    this year started, and the prior year-to-date is the window of the same
    length one year back.
    """
    ending = [w for w in all_windows if w.end == period_end]
    if not ending:
        return None
    ytd = max(ending, key=lambda w: w.days)
    if _is_annual(ytd):
        return ytd.val

    fiscal_year_end = ytd.start - timedelta(days=1)
    prior_fy = next(
        (w for w in all_windows if _is_annual(w) and abs((w.end - fiscal_year_end).days) <= CONTIGUITY_SLACK_DAYS),
        None,
    )
    if prior_fy is None:
        return None

    target_end = period_end - timedelta(days=365)
    prior_ytd = next(
        (
            w
            for w in all_windows
            if abs((w.end - target_end).days) <= YEAR_BACK_SLACK_DAYS and abs(w.days - ytd.days) <= LENGTH_SLACK_DAYS
        ),
        None,
    )
    if prior_ytd is None:
        return None
    return ytd.val + prior_fy.val - prior_ytd.val


def trailing_twelve(windows: Iterable[Duration], *, period_end: date) -> float | None:
    """The twelve months ending at ``period_end``, or ``None``.

    An annual duration ending there is used as reported. Otherwise the year-to-
    date arithmetic is tried, then a four-quarter chain; anything less yields
    nothing rather than a short year.
    """
    all_windows = list(windows)
    ending = [w for w in all_windows if w.end == period_end]
    annual = next((w for w in ending if _is_annual(w)), None)
    if annual is not None:
        return annual.val

    from_ytd = _from_year_to_date(all_windows, period_end=period_end)
    if from_ytd is not None:
        return from_ytd

    quarters = sorted((w for w in all_windows if _is_quarter(w) and w.end <= period_end), key=lambda w: w.end)
    if not quarters or quarters[-1].end != period_end:
        return None

    chain = [quarters[-1]]
    for window in reversed(quarters[:-1]):
        if len(chain) == 4:
            break
        gap = (chain[-1].start - window.end).days
        if 0 <= gap <= CONTIGUITY_SLACK_DAYS:
            chain.append(window)
    if len(chain) != 4:
        return None
    return sum(w.val for w in chain)


def latest_instant(instants: Mapping[date, float], *, period_end: date, tolerance_days: int = 10) -> float | None:
    """The balance reported at ``period_end``, or the nearest one just before it.

    The tolerance covers a filer whose balance-sheet date sits a few days off the
    period the flows were measured over — a 52/53-week calendar does this every
    year. Anything older than the tolerance is a different quarter's balance
    sheet and is refused, because pairing last quarter's equity with this
    quarter's earnings misstates the return on it.
    """
    if not instants:
        return None
    exact = instants.get(period_end)
    if exact is not None:
        return exact
    floor = period_end - timedelta(days=tolerance_days)
    candidates = [(when, value) for when, value in instants.items() if floor <= when <= period_end]
    if not candidates:
        return None
    return max(candidates, key=lambda pair: pair[0])[1]


def reporting_periods(windows: Iterable[Duration], instants: Iterable[date], *, limit: int = 0) -> list[date]:
    """Period ends worth building a row for, newest first.

    Driven by the dates the filer actually reported rather than by a calendar:
    a company with a June fiscal year has no March period, and generating one
    would produce a row of NULLs that a screen would read as a covered company
    with no earnings.
    """
    ends = {w.end for w in windows} | set(instants)
    ordered = sorted(ends, reverse=True)
    return ordered[:limit] if limit else ordered
