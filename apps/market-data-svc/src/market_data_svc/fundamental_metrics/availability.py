"""When a figure may first be claimed to have been known.

The US side has a fact for this: SEC records the filing date on every value, so
``available_from`` is measured, not guessed.

BIST does not. İş Yatırım's ``MaliTablo`` payload carries no disclosure date, and
KAP's report dates are not in this lane's store. So the date is estimated from
Türkiye's statutory reporting deadlines — and the estimate is deliberately the
LATE end of them.

That direction is the whole point. A screen that assumes it knew a figure too
early does not lose accuracy, it gains foresight: it ranks companies on
statements that were still unpublished and produces a backtest edge that cannot
be traded. Assuming it knew too late merely costs a few weeks of signal. Given
one has to be wrong, being wrong late is the only safe choice.

Every estimated row is flagged, so a reader can tell a measured date from a
modelled one, and so a later version that ingests KAP's actual disclosure dates
can replace exactly those rows.
"""

from __future__ import annotations

from datetime import date, timedelta

#: Statutory maxima under Turkish capital-market rules, taken at the CONSOLIDATED
#: (longer) end because a consolidated filer is the common case among the names
#: a screen ranks, and the longer deadline is the later — therefore safer — date.
ANNUAL_DEADLINE_DAYS = 70
INTERIM_DEADLINE_DAYS = 49

#: Added on top of the deadline. Companies file on the last days far more often
#: than early, and the İş Yatırım endpoint itself lags the KAP disclosure.
FILING_GRACE_DAYS = 10


def bist_available_from(period_end: date, *, donem_ay: int) -> date:
    """A conservative first date on which a BIST statement could have been read.

    ``donem_ay`` is the source's own period key: 12 is the annual report, which
    has the longer deadline.
    """
    deadline = ANNUAL_DEADLINE_DAYS if donem_ay == 12 else INTERIM_DEADLINE_DAYS
    return period_end + timedelta(days=deadline + FILING_GRACE_DAYS)
