"""Reading company financial statements from İş Yatırım's ``MaliTablo``.

The endpoint answers with the whole report — balance sheet, income statement and
cash flow as a flat list of coded line items — and takes four (year, period)
pairs per request, so one call covers a company-year.

Three properties of the source drive everything here.

**The statement group is not discoverable, only probeable.** ``financialGroup``
must be ``XI_29`` for an industrial and ``UFRS`` (solo) or ``UFRS_K``
(consolidated) for a bank. Nothing in KAP or in the İş Yatırım payloads says
which a company is — ``kapMemberType`` is ``IGS`` for all 804 of them. Asking
with the wrong group does not fail: it returns ``ok:true`` and an empty list,
exactly like a company with no filings. So the group is found by asking in turn
and remembered, and an empty answer from the LAST candidate is the only one that
means "no data".

**The figures are cumulative from the start of the year.** ``period=6`` is the
first half, not the second quarter. Nothing in this module undoes that; the
period key is stored verbatim and :func:`trailing_twelve` is where the
arithmetic lives, so the raw store stays a faithful copy of the source.

**The request must carry exactly four (year, period) pairs.** Asking for one or
two returns ``ok:true`` and an empty list — the third shape of silent success
this source has, and indistinguishable from the other two. :func:`pad_periods`
fills the request out and the caller keeps only what it asked for.

**Zero is a real number here.** Line items a company does not use come back as
``"0"``, and so do items it genuinely reports as zero. They are stored as zero
rather than dropped: absence and zero look identical in this payload, and
inventing a distinction the source does not make would be worse than keeping
both as the number it sent.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from platform_observability import get_logger

logger = get_logger(__name__)

#: Candidate statement groups, in probe order. Two decisions are encoded here.
#:
#: Industrials outnumber banks by roughly forty to one, so ``XI_29`` first costs
#: the fewest requests overall.
#:
#: For a bank, ``UFRS_K`` (consolidated) comes before ``UFRS`` (solo) because a
#: bank is valued on the group it controls, not on the parent alone — GARAN's
#: two answers differ by billions. Solo remains the fallback for a bank that
#: files no consolidated statement.
FINANCIAL_GROUPS: tuple[str, ...] = ("XI_29", "UFRS_K", "UFRS")

#: The four cumulative periods the endpoint indexes by. Months from January.
PERIODS: tuple[int, ...] = (3, 6, 9, 12)

#: Last calendar day of each reporting period, for the derived ``donem`` date.
_PERIOD_END_DAY = {3: (3, 31), 6: (6, 30), 9: (9, 30), 12: (12, 31)}

#: How many (year, period) pairs the endpoint insists on. Not a batching choice:
#: a request with fewer answers success and nothing.
REQUIRED_PERIOD_SLOTS = 4


@dataclass(frozen=True)
class FinancialLine:
    """One coded line of one statement, as the source reported it."""

    ticker: str
    yil: int
    donem_ay: int
    grup: str
    kalem_kodu: str
    kalem_adi: str | None
    kalem_adi_en: str | None
    deger: float | None

    @property
    def donem(self) -> date:
        month, day = _PERIOD_END_DAY[self.donem_ay]
        return date(self.yil, month, day)


def period_end(yil: int, donem_ay: int) -> date:
    month, day = _PERIOD_END_DAY[donem_ay]
    return date(yil, month, day)


def pad_periods(periods: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Fill a period list out to the four slots the endpoint requires.

    The padding repeats the last pair, so the extra columns are duplicates the
    caller discards rather than periods it did not ask for. Asking with fewer
    than four slots returns an empty body — success-shaped, and identical to
    both "wrong statement group" and "company filed nothing".
    """
    if not periods:
        return []
    padded = list(periods[:REQUIRED_PERIOD_SLOTS])
    while len(padded) < REQUIRED_PERIOD_SLOTS:
        padded.append(padded[-1])
    return padded


def _num(value: Any) -> float | None:
    """Statement figures arrive as strings, and an unusable one is not a zero."""
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_financials(
    ticker: str,
    payload: Any,
    *,
    grup: str,
    periods: list[tuple[int, int]],
) -> list[FinancialLine]:
    """Flatten one ``MaliTablo`` response into per-period lines.

    ``periods`` is the (year, month) list that was requested, in order, because
    the response identifies its columns only by position: ``value1`` belongs to
    ``year1``/``period1`` and there is nothing in the row that says so.

    An empty or malformed payload yields no lines rather than raising. The
    caller distinguishes "wrong group" from "no filings" by whether any group
    answered, which it cannot do if this raises on the first miss.
    """
    if not isinstance(payload, dict):
        return []
    rows = payload.get("value")
    if not isinstance(rows, list) or not rows:
        return []

    out: list[FinancialLine] = []
    #: Padding repeats a pair, so the same (item, year, period) can arrive twice.
    #: A duplicate would make the upsert touch one row twice in a statement,
    #: which Postgres refuses outright.
    seen: set[tuple[str, int, int]] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = str(row.get("itemCode") or "").strip()
        if not code:
            continue
        name_tr = (row.get("itemDescTr") or "").strip() or None
        name_en = (row.get("itemDescEng") or "").strip() or None
        for index, (yil, donem_ay) in enumerate(periods, start=1):
            if donem_ay not in _PERIOD_END_DAY:
                continue
            if (code, yil, donem_ay) in seen:
                continue
            value = _num(row.get(f"value{index}"))
            if value is None:
                continue
            seen.add((code, yil, donem_ay))
            out.append(
                FinancialLine(
                    ticker=ticker,
                    yil=yil,
                    donem_ay=donem_ay,
                    grup=grup,
                    kalem_kodu=code,
                    kalem_adi=name_tr,
                    kalem_adi_en=name_en,
                    deger=value,
                )
            )
    return out


def trailing_twelve(cumulative: dict[tuple[int, int], float]) -> dict[tuple[int, int], float]:
    """Turn cumulative-from-January flows into trailing twelve-month figures.

    ``cumulative`` maps (year, month) to the year-to-date figure the source
    reported. The result maps the same keys to the twelve months ending there:

        LTM(y, m) = YTD(y, m) + FY(y-1) - YTD(y-1, m)

    A December key is already a full year and passes through. A key whose prior
    year is incomplete is omitted rather than approximated — a half-built
    trailing figure understates earnings by up to half, and an understated
    denominator is what makes a company look cheap.

    Only flow items (income statement, cash flow) may be passed here. Balance
    sheet items are point-in-time and must be read at the period directly.
    """
    out: dict[tuple[int, int], float] = {}
    for (yil, ay), ytd in cumulative.items():
        if ay == 12:
            out[(yil, ay)] = ytd
            continue
        prior_full = cumulative.get((yil - 1, 12))
        prior_ytd = cumulative.get((yil - 1, ay))
        if prior_full is None or prior_ytd is None:
            continue
        out[(yil, ay)] = ytd + prior_full - prior_ytd
    return out


def quarterly(cumulative: dict[tuple[int, int], float]) -> dict[tuple[int, int], float]:
    """Turn cumulative-from-January flows into standalone quarters.

    Q1 is the year's first cumulative figure and passes through; every later
    quarter is the difference from the one before it. A quarter whose
    predecessor is missing is omitted — the difference against a hole is the
    year-to-date figure wearing a quarter's label, and it would read as a
    spectacular earnings jump.
    """
    out: dict[tuple[int, int], float] = {}
    for (yil, ay), ytd in cumulative.items():
        if ay == 3:
            out[(yil, ay)] = ytd
            continue
        previous = cumulative.get((yil, ay - 3))
        if previous is None:
            continue
        out[(yil, ay)] = ytd - previous
    return out
