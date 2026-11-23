"""V1b — SEC company facts for the US universe.

Four hazards are what these tests exist for.

**Point-in-time.** A fact is stored with the date it became public, and every
restatement is kept. Collapsing a period to its newest value would let a
backtest read figures nobody could have seen — the single most effective way to
manufacture an edge that does not exist.

**Duration versus instant.** A 10-Q reports net income for the quarter AND for
the year to date, both ending the same day, in the same filing. Without the
start date in a fact's identity one overwrites the other, and a quarter wearing
a nine-month figure is a three-fold earnings beat.

**Tag drift.** Companies move between ``Revenues``,
``RevenueFromContractWithCustomerExcludingAssessedTax`` and ``SalesRevenueNet``
for the same line. A screen that reads one of them loses part of the market to
NULLs — which in a value ranking is not "no answer" but "not cheap", because a
company with no earnings yield never reaches the cheap decile.

**A missing daily index answers 403, not 404.** Asking for today's filings
before SEC's nightly build looks exactly like being blocked. Neither is a
credential problem: there are no credentials.

**The bulk archive is not type-consistent with the live API.** ``cik`` is an
integer from ``data.sec.gov`` and, in the archive, an integer, a bare string or
a zero-padded string depending on the filer. Type-checking it dropped 710
companies — a quarter of the universe — and looked exactly like SEC having no
facts for them.
"""

from __future__ import annotations

from datetime import date

import pytest
from market_data_svc.us_fundamentals.concepts import CONCEPTS, DEI_TAGS, STORED_FORMS, STORED_TAGS, resolve
from market_data_svc.us_fundamentals.sec import parse_company_facts, parse_daily_index, parse_ticker_map

pytestmark = pytest.mark.unit


def _facts(*entries: dict[str, object], tag: str = "NetIncomeLoss", unit: str = "USD") -> dict[str, object]:
    return {"cik": 320193, "facts": {"us-gaap": {tag: {"units": {unit: list(entries)}}}}}


# --- Point-in-time -----------------------------------------------------------


def test_every_restatement_is_kept_as_its_own_fact() -> None:
    """The same period reported twice is two facts, told apart by accn and filed.

    Apple's Q2 equity arrives in the Q2 10-Q and again, revised, in the Q3 10-Q.
    """
    payload = _facts(
        {"end": "2026-03-28", "val": 100, "accn": "A-1", "form": "10-Q", "filed": "2026-05-01"},
        {"end": "2026-03-28", "val": 106, "accn": "A-2", "form": "10-Q", "filed": "2026-07-31"},
    )

    parsed = parse_company_facts(payload)

    assert [(f.accn, f.filed, f.val) for f in parsed] == [
        ("A-1", date(2026, 5, 1), 100.0),
        ("A-2", date(2026, 7, 31), 106.0),
    ]


def test_a_fact_with_no_filed_date_is_dropped() -> None:
    """It could never be read point-in-time, and keeping it would let a caller
    that forgot to filter read a value from the future."""
    payload = _facts(
        {"end": "2026-03-28", "val": 100, "accn": "A-1", "form": "10-Q"},
        {"end": "2026-03-28", "val": 106, "accn": "A-2", "form": "10-Q", "filed": "2026-07-31"},
    )

    assert [f.accn for f in parse_company_facts(payload)] == ["A-2"]


# --- Duration versus instant -------------------------------------------------


def test_quarter_and_year_to_date_are_separate_facts() -> None:
    """Same end, same filing, same tag — only the start date tells them apart."""
    payload = _facts(
        {"start": "2026-03-29", "end": "2026-06-27", "val": 20, "accn": "A", "form": "10-Q", "filed": "2026-07-31"},
        {"start": "2025-09-29", "end": "2026-06-27", "val": 70, "accn": "A", "form": "10-Q", "filed": "2026-07-31"},
    )

    parsed = parse_company_facts(payload)

    assert [(f.period_start, f.val) for f in parsed] == [
        (date(2026, 3, 29), 20.0),
        (date(2025, 9, 29), 70.0),
    ]


def test_an_instant_has_no_start_date() -> None:
    payload = _facts({"end": "2026-06-27", "val": 5, "accn": "A", "form": "10-Q", "filed": "2026-07-31"})

    assert parse_company_facts(payload)[0].period_start is None


# --- What is kept ------------------------------------------------------------


def test_only_periodic_reports_are_kept() -> None:
    """An 8-K carries the same tags for a press release — unaudited and
    differently scoped — and would sit beside audited figures under one period."""
    payload = _facts(
        {"end": "2026-06-27", "val": 1, "accn": "A", "form": "8-K", "filed": "2026-07-01"},
        {"end": "2026-06-27", "val": 2, "accn": "B", "form": "10-Q", "filed": "2026-07-31"},
    )

    assert [f.form for f in parse_company_facts(payload)] == ["10-Q"]
    assert "8-K" not in STORED_FORMS


def test_facts_older_than_the_price_series_are_dropped() -> None:
    """A fundamental with no price to divide it by ranks nothing."""
    payload = _facts(
        {"end": "2009-06-27", "val": 1, "accn": "A", "form": "10-K", "filed": "2009-10-01"},
        {"end": "2026-06-27", "val": 2, "accn": "B", "form": "10-Q", "filed": "2026-07-31"},
    )

    assert [f.period_end.year for f in parse_company_facts(payload)] == [2026]


def test_tags_outside_the_whitelist_are_not_stored() -> None:
    payload = {
        "cik": 1,
        "facts": {
            "us-gaap": {
                "SomeTagNobodyReads": {
                    "units": {
                        "USD": [{"end": "2026-06-27", "val": 1, "accn": "A", "form": "10-Q", "filed": "2026-07-31"}]
                    }
                }
            }
        },
    }

    assert parse_company_facts(payload) == []


def test_taxonomy_is_part_of_a_facts_identity() -> None:
    """Share counts live under `dei`, everything else under `us-gaap`; the same
    tag name can exist under two taxonomies meaning different things."""
    payload = {
        "cik": 1,
        "facts": {
            "dei": {
                "EntityCommonStockSharesOutstanding": {
                    "units": {
                        "shares": [
                            {"end": "2026-06-27", "val": 15_000, "accn": "A", "form": "10-Q", "filed": "2026-07-31"}
                        ]
                    }
                }
            }
        },
    }

    parsed = parse_company_facts(payload)

    assert [(f.taxonomy, f.unit, f.val) for f in parsed] == [("dei", "shares", 15_000.0)]
    assert "EntityCommonStockSharesOutstanding" in DEI_TAGS
    assert "EntityCommonStockSharesOutstanding" in STORED_TAGS


def test_cik_is_accepted_in_every_shape_sec_uses() -> None:
    """int from the live API; str and zero-padded str in the bulk archive.

    This is the bug that silently lost 710 companies on the first bulk load.
    """
    entry = {"end": "2026-06-27", "val": 1, "accn": "A", "form": "10-Q", "filed": "2026-07-31"}
    body = {"facts": {"us-gaap": {"Assets": {"units": {"USD": [entry]}}}}}

    for shape in (2115436, "2115436", "0002115436"):
        parsed = parse_company_facts({**body, "cik": shape})
        assert [f.cik for f in parsed] == [2115436], shape


def test_a_caller_supplied_cik_wins_over_the_payload() -> None:
    """The archive's member name is authoritative where the payload field is not
    even type-stable."""
    payload = {
        "cik": "not a number",
        "facts": {
            "us-gaap": {
                "Assets": {
                    "units": {
                        "USD": [{"end": "2026-06-27", "val": 1, "accn": "A", "form": "10-Q", "filed": "2026-07-31"}]
                    }
                }
            }
        },
    }

    assert [f.cik for f in parse_company_facts(payload, cik=42)] == [42]


def test_a_period_ending_long_after_the_filing_is_dropped() -> None:
    """A debt maturity schedule tagged as a period end reads as the newest known
    balance-sheet figure. A cover-page share count dated a few days ahead of the
    filing is legitimate and stays."""
    payload = _facts(
        {"end": "2030-09-30", "val": 999, "accn": "A", "form": "10-Q", "filed": "2026-07-31"},
        {"end": "2026-08-05", "val": 7, "accn": "B", "form": "10-Q", "filed": "2026-07-31"},
    )

    assert [(f.period_end.year, f.val) for f in parse_company_facts(payload)] == [(2026, 7.0)]


def test_an_implausible_fiscal_year_becomes_null() -> None:
    """One 10-K in the bulk archive carries ``fy: 43646`` — an Excel serial date
    leaked through a filing agent. The label is cosmetic (period_start and
    period_end identify the period), so it is dropped rather than stored or
    allowed to widen the column."""
    payload = _facts(
        {"end": "2026-06-27", "val": 1, "accn": "A", "form": "10-Q", "filed": "2026-07-31", "fy": 43646},
        {"end": "2026-03-28", "val": 2, "accn": "B", "form": "10-Q", "filed": "2026-05-01", "fy": 2026},
    )

    assert [f.fy for f in parse_company_facts(payload)] == [None, 2026]


# --- Tag drift ---------------------------------------------------------------


def test_the_first_available_tag_answers_a_concept() -> None:
    assert resolve("revenue", {"Revenues": 10.0}) == ("Revenues", 10.0)
    assert resolve(
        "revenue",
        {"Revenues": 10.0, "RevenueFromContractWithCustomerExcludingAssessedTax": 12.0},
    ) == ("RevenueFromContractWithCustomerExcludingAssessedTax", 12.0)


def test_alternatives_are_never_summed() -> None:
    """Two tags for one line are two ways of saying it, not two parts of it."""
    picked = resolve("revenue", {"Revenues": 10.0, "SalesRevenueNet": 7.0})

    assert picked is not None
    assert picked[1] == 10.0


def test_an_unanswered_concept_is_none_not_zero() -> None:
    """Zero would rank as the most expensive company in the market; None is
    excluded from the ranking, which is the honest answer."""
    assert resolve("revenue", {"Assets": 5.0}) is None
    assert resolve("not_a_concept", {"Revenues": 1.0}) is None


def test_net_income_prefers_the_parents_share() -> None:
    """ProfitLoss includes minority interests. Dividing a consolidated profit by
    the parent's market cap overstates every holding company's earnings yield."""
    assert CONCEPTS["net_income"].index("NetIncomeLoss") < CONCEPTS["net_income"].index("ProfitLoss")


# --- The ticker map and the daily index --------------------------------------


def test_ticker_map_is_keyed_by_symbol() -> None:
    payload = {
        "0": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"},
        "1": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
    }

    assert parse_ticker_map(payload) == {"NVDA": 1045810, "AAPL": 320193}


def test_share_classes_share_one_cik() -> None:
    """GOOG and GOOGL are one filer; the facts belong to the company."""
    payload = {
        "0": {"cik_str": 1652044, "ticker": "GOOGL", "title": "Alphabet"},
        "1": {"cik_str": 1652044, "ticker": "GOOG", "title": "Alphabet"},
    }

    assert parse_ticker_map(payload) == {"GOOGL": 1652044, "GOOG": 1652044}


_INDEX = """Description:           Daily Index of EDGAR Dissemination Feed by Form Type
Last Data Received:    Sep 4, 2026

Form Type   Company Name                                                  CIK      Date Filed  File Name
---------------------------------------------------------------------------------------------------
1-A/A            Agentiq Sports 1 Series LLC                              2105654     20260904    edgar/data/x.txt
10-Q             Apple Inc.                                               320193      20260904    edgar/data/y.txt
10-K             Some Long Company Name Inc.                              789019      20260904    edgar/data/z.txt
8-K              Noise Corp                                               111111      20260904    edgar/data/w.txt
"""


def test_daily_index_keeps_only_periodic_reports() -> None:
    assert parse_daily_index(_INDEX) == [320193, 789019]


def test_daily_index_handles_names_containing_spaces() -> None:
    """Rows are split from the right: the trailing three fields never contain
    spaces, the company name usually does."""
    assert 789019 in parse_daily_index(_INDEX)


def test_daily_index_deduplicates_a_filer() -> None:
    doubled = _INDEX + "10-Q             Apple Inc.   320193      20260904    edgar/data/y2.txt\n"

    assert parse_daily_index(doubled).count(320193) == 1
