"""V1 — Borsa İstanbul company statements and sectors.

Three failure modes are what these tests exist for, and each has already cost
this platform something in a neighbouring lane.

**A wrong statement group returns success and nothing.** ``financialGroup`` is
``XI_29`` for an industrial and ``UFRS``/``UFRS_K`` for a bank, and asking with
the wrong one answers ``ok:true`` with an empty ``value`` list — exactly like a
company that never filed. The same silent-success shape as ``ChartData.aspx``
answering an unknown method name, which is how 495k rows were once written under
the wrong dates.

**The figures are cumulative from January.** ``period=6`` is the first half, not
the second quarter. A trailing-twelve figure built by summing four cumulative
periods double-counts the year, and a "quarter" read straight off ``period=12``
is the whole year wearing a quarter's label. Either one makes a company look
several times cheaper than it is, which is precisely the direction a value
screen is blind to.

**A company can carry two stock codes.** KAP's sector rows pair a sector with a
comma-separated code list, and matching sector and codes in separate passes
would drift the moment one company has two.
"""

from __future__ import annotations

from datetime import date

import pytest
from market_data_svc.bist.financials import (
    FINANCIAL_GROUPS,
    REQUIRED_PERIOD_SLOTS,
    pad_periods,
    parse_financials,
    period_end,
    quarterly,
    trailing_twelve,
)
from market_data_svc.bist.sectors import parse_sectors

pytestmark = pytest.mark.unit


# --- Statement parsing -------------------------------------------------------


def _payload(*rows: dict[str, object]) -> dict[str, object]:
    return {"ok": True, "errorCode": None, "value": list(rows)}


def test_parses_one_line_per_requested_period() -> None:
    payload = _payload(
        {
            "itemCode": "3C",
            "itemDescTr": "Satış Gelirleri",
            "itemDescEng": "Sales Revenue",
            "value1": "408036000000",
            "value2": "352676000000",
        }
    )

    lines = parse_financials("THYAO", payload, grup="XI_29", periods=[(2025, 6), (2025, 3)])

    assert [(line.yil, line.donem_ay, line.deger) for line in lines] == [
        (2025, 6, 408036000000.0),
        (2025, 3, 352676000000.0),
    ]
    assert lines[0].kalem_adi == "Satış Gelirleri"
    assert lines[0].kalem_adi_en == "Sales Revenue"


def test_columns_are_positional_not_labelled() -> None:
    """``value1`` belongs to ``year1``/``period1`` and the row never says so.

    Swapping the requested order must swap the stored periods; if it does not,
    every figure is filed under the wrong quarter.
    """
    payload = _payload({"itemCode": "3C", "value1": "100", "value2": "200"})

    forward = parse_financials("X", payload, grup="XI_29", periods=[(2024, 3), (2024, 6)])
    reverse = parse_financials("X", payload, grup="XI_29", periods=[(2024, 6), (2024, 3)])

    assert {(line.yil, line.donem_ay): line.deger for line in forward} == {(2024, 3): 100.0, (2024, 6): 200.0}
    assert {(line.yil, line.donem_ay): line.deger for line in reverse} == {(2024, 6): 100.0, (2024, 3): 200.0}


def test_wrong_group_yields_nothing_rather_than_raising() -> None:
    """A bank asked under XI_29 gets ``ok:true`` and an empty list.

    It must not raise: the caller establishes the group by trying each candidate
    in turn, and an exception on the first miss would make a bank look like a
    company with no filings.
    """
    assert parse_financials("GARAN", _payload(), grup="XI_29", periods=[(2025, 12)]) == []
    assert parse_financials("GARAN", None, grup="XI_29", periods=[(2025, 12)]) == []
    assert parse_financials("GARAN", {"ok": True}, grup="XI_29", periods=[(2025, 12)]) == []


def test_industrials_are_probed_before_banks() -> None:
    """Order is a cost decision: industrials outnumber banks ~40:1."""
    assert FINANCIAL_GROUPS[0] == "XI_29"
    assert set(FINANCIAL_GROUPS) == {"XI_29", "UFRS_K", "UFRS"}
    # Consolidated before solo: a bank is valued on the group it controls.
    assert FINANCIAL_GROUPS.index("UFRS_K") < FINANCIAL_GROUPS.index("UFRS")


def test_zero_is_stored_as_zero_not_dropped() -> None:
    """The source reports unused line items as "0" and real zeroes as "0".

    Inventing a distinction it does not make would be worse than keeping both.
    """
    lines = parse_financials("X", _payload({"itemCode": "1BE", "value1": "0"}), grup="XI_29", periods=[(2025, 6)])
    assert [line.deger for line in lines] == [0.0]


def test_unparseable_value_is_omitted_not_zeroed() -> None:
    lines = parse_financials(
        "X", _payload({"itemCode": "3C", "value1": "", "value2": "5"}), grup="XI_29", periods=[(2025, 6), (2025, 3)]
    )
    assert [(line.donem_ay, line.deger) for line in lines] == [(3, 5.0)]


def test_a_short_request_is_padded_to_four_slots() -> None:
    """The endpoint answers ``ok:true`` and nothing to a request with fewer than
    four (year, period) pairs — the third silent-success shape in this source,
    and indistinguishable from a wrong statement group or an unfiled company."""
    assert pad_periods([(2025, 12)]) == [(2025, 12)] * REQUIRED_PERIOD_SLOTS
    assert pad_periods([(2025, 12), (2025, 6)]) == [(2025, 12), (2025, 6), (2025, 6), (2025, 6)]
    assert pad_periods([]) == []


def test_padding_never_grows_a_full_request() -> None:
    full = [(2025, 3), (2025, 6), (2025, 9), (2025, 12)]
    assert pad_periods(full) == full
    assert pad_periods([*full, (2024, 12)]) == full


def test_padded_duplicates_are_collapsed() -> None:
    """A repeated slot returns the same column twice. Two rows for one
    (item, year, period) would make the upsert touch a row twice in one
    statement, which Postgres refuses outright."""
    payload = _payload({"itemCode": "3C", "value1": "10", "value2": "10", "value3": "10", "value4": "10"})

    lines = parse_financials("X", payload, grup="XI_29", periods=pad_periods([(2025, 12)]))

    assert [(line.yil, line.donem_ay, line.deger) for line in lines] == [(2025, 12, 10.0)]


def test_period_end_dates() -> None:
    assert period_end(2025, 3) == date(2025, 3, 31)
    assert period_end(2025, 6) == date(2025, 6, 30)
    assert period_end(2024, 12) == date(2024, 12, 31)


# --- The cumulative trap -----------------------------------------------------


def test_trailing_twelve_uses_prior_year_not_a_sum_of_periods() -> None:
    """LTM(y, m) = YTD(y, m) + FY(y-1) - YTD(y-1, m).

    With H1 2025 at 60, FY2024 at 100 and H1 2024 at 40, the twelve months to
    June 2025 are 120. Summing the four cumulative periods of 2025 would give a
    far larger number and halve every multiple built on it.
    """
    cumulative = {(2024, 6): 40.0, (2024, 12): 100.0, (2025, 6): 60.0}

    assert trailing_twelve(cumulative)[(2025, 6)] == 120.0


def test_december_is_already_a_full_year() -> None:
    assert trailing_twelve({(2024, 12): 100.0})[(2024, 12)] == 100.0


def test_trailing_twelve_omits_periods_with_an_incomplete_prior_year() -> None:
    """A half-built trailing figure understates earnings by up to half, and an
    understated denominator is what makes a company look cheap."""
    assert trailing_twelve({(2025, 6): 60.0, (2024, 12): 100.0}) == {(2024, 12): 100.0}
    assert trailing_twelve({(2025, 6): 60.0, (2024, 6): 40.0}) == {}


def test_quarterly_differences_the_cumulative_series() -> None:
    cumulative = {(2025, 3): 10.0, (2025, 6): 25.0, (2025, 9): 45.0, (2025, 12): 60.0}

    assert quarterly(cumulative) == {(2025, 3): 10.0, (2025, 6): 15.0, (2025, 9): 20.0, (2025, 12): 15.0}


def test_quarterly_omits_a_quarter_whose_predecessor_is_missing() -> None:
    """Differencing against a hole yields the year-to-date figure labelled as a
    quarter, which reads as a spectacular earnings jump."""
    assert quarterly({(2025, 3): 10.0, (2025, 9): 45.0}) == {(2025, 3): 10.0}


# --- Sectors -----------------------------------------------------------------


_SECTOR_ROW = (
    '\\"sectorName\\":\\"{sektor}\\",\\"sectorOid\\":\\"OID{index}\\",'
    '\\"sectorNo\\":\\"{kod}\\",\\"mkkMemberOid\\":\\"MKK{index}\\",'
    '\\"stockCode\\":\\"{kodlar}\\",\\"title\\":\\"{unvan}\\"'
)


def _sector_html(*rows: tuple[str, str, str, str]) -> str:
    return (
        "prefix"
        + "},{".join(
            _SECTOR_ROW.format(sektor=s, kod=k, kodlar=c, unvan=u, index=i) for i, (s, k, c, u) in enumerate(rows)
        )
        + "suffix"
    )


def test_parses_sector_per_ticker() -> None:
    html = _sector_html(
        ("BANKALAR", "008000.001000.", "AKBNK", "AKBANK T.A.Ş."),
        ("ULAŞTIRMA VE DEPOLAMA", "007000.001000.", "THYAO", "TÜRK HAVA YOLLARI A.O."),
    )

    assignments = parse_sectors(html)

    assert [(a.ticker, a.sektor, a.sektor_kodu) for a in assignments] == [
        ("AKBNK", "BANKALAR", "008000.001000."),
        ("THYAO", "ULAŞTIRMA VE DEPOLAMA", "007000.001000."),
    ]


def test_a_company_with_two_codes_yields_both_under_one_sector() -> None:
    """Both codes trade and both are ranked; matching sector and codes in
    separate passes would let a ticker borrow its neighbour's sector."""
    html = _sector_html(("BANKALAR", "008000.001000.", "ALBRK, ALK", "ALBARAKA TÜRK"))

    assignments = parse_sectors(html)

    assert [(a.ticker, a.sektor) for a in assignments] == [
        ("ALBRK", "BANKALAR"),
        ("ALK", "BANKALAR"),
    ]


def test_empty_stock_code_is_skipped() -> None:
    """KAP lists unlisted subsidiaries under a sector with no stock code."""
    html = _sector_html(("VARLIK YÖNETİM ŞİRKETLERİ", "008000.081300.", "", "SÜMER VARLIK"))

    assert parse_sectors(html) == []
