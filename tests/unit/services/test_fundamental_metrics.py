"""V2 — turning two sources of raw statements into one comparable table.

The failures worth pinning are all quiet ones: they produce a number rather than
an error, and a wrong number in a value ranking moves a company several deciles
in the direction the screen is least able to question.

**Zero is not "missing".** A company with zero equity is infinitely expensive on
price-to-book; one with zero debt is perfectly safe. Both are conclusions drawn
from an absence, and both would rank.

**A ratio with a non-positive denominator is undefined, not large.** Return on
equity means nothing for a company with negative equity, and net-debt-to-EBITDA
means nothing for a loss-maker. Those are precisely the companies a value screen
surfaces, so it is not an edge case.

**A partial sum is worse than no sum.** Total debt built from the long-term leg
alone is not "debt with a gap" — it is a company that looks less indebted than it
is. Same for three quarters standing in for a year.

**A delisted ticker gets reassigned.** Sixteen US symbols in the store hold two
different companies spliced into one price series.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from market_data_svc.fundamental_metrics import bist_map
from market_data_svc.fundamental_metrics.availability import bist_available_from
from market_data_svc.fundamental_metrics.builder import dominant_currency
from market_data_svc.fundamental_metrics.derive import (
    derive_ratios,
    derive_totals,
    divide,
    piotroski_f_score,
)
from market_data_svc.fundamental_metrics.series import BREAK_GAP_DAYS, assess
from market_data_svc.fundamental_metrics.us_ltm import Duration, latest_instant, trailing_twelve

pytestmark = pytest.mark.unit


# --- Undefined answers -------------------------------------------------------


def test_a_missing_input_is_none_not_zero() -> None:
    assert divide(None, 10.0) is None
    assert divide(10.0, None) is None


def test_a_non_positive_denominator_is_undefined() -> None:
    """Negative equity does not make a return spectacular, it makes it
    meaningless — and negative-equity companies are what a value screen finds."""
    assert divide(100.0, -50.0) is None
    assert divide(100.0, 0.0) is None
    assert divide(100.0, -50.0, positive_only=False) == -2.0


def test_ratios_are_none_where_the_input_is_missing() -> None:
    ratios = derive_ratios({"revenue": 100.0})

    assert ratios["gross_margin"] is None
    assert ratios["roa"] is None
    assert ratios["current_ratio"] is None


def test_net_debt_to_ebitda_is_undefined_for_a_loss_maker() -> None:
    figures = derive_totals({"debt_current": 30.0, "debt_long_term": 70.0, "cash": 10.0, "operating_income": -50.0})

    assert figures["net_debt"] == 90.0
    assert derive_ratios(figures)["net_debt_to_ebitda"] is None


# --- Definitions -------------------------------------------------------------


def test_total_debt_needs_both_legs() -> None:
    """Half a sum reads as a less indebted company, not as a missing number."""
    assert derive_totals({"debt_current": 30.0, "debt_long_term": 70.0})["debt_total"] == 100.0
    assert derive_totals({"debt_long_term": 70.0})["debt_total"] is None


def test_ebitda_adds_back_the_non_cash_charge() -> None:
    assert derive_totals({"operating_income": 100.0, "depreciation_amortisation": 20.0})["ebitda"] == 120.0


def test_a_negative_da_is_added_back_by_magnitude() -> None:
    """Cash-flow layouts report the charge negative and income statements report
    it positive. Adding the signed value would subtract it half the time."""
    assert derive_totals({"operating_income": 100.0, "depreciation_amortisation": -20.0})["ebitda"] == 120.0


def test_ebitda_without_da_falls_back_to_operating_profit() -> None:
    """Conservative on purpose: a smaller EBITDA makes leverage look worse, not
    better, so a missing charge cannot flatter a company."""
    assert derive_totals({"operating_income": 100.0})["ebitda"] == 100.0


def test_free_cash_flow_subtracts_capex_by_magnitude() -> None:
    assert derive_totals({"operating_cash_flow": 100.0, "capex": 30.0})["free_cash_flow"] == 70.0
    assert derive_totals({"operating_cash_flow": 100.0, "capex": -30.0})["free_cash_flow"] == 70.0


def test_accruals_keep_their_sign() -> None:
    """Profit that has not become cash is the signal; the sign is the whole of it."""
    ratios = derive_ratios({"net_income": 100.0, "operating_cash_flow": 40.0, "assets": 1000.0})

    assert ratios["accruals"] == pytest.approx(0.06)


# --- Piotroski ---------------------------------------------------------------


def _year(**kwargs: float) -> dict[str, float | None]:
    base: dict[str, float | None] = {
        "net_income": 100.0,
        "assets": 1000.0,
        "operating_cash_flow": 150.0,
        "debt_long_term": 200.0,
        "assets_current": 300.0,
        "liabilities_current": 200.0,
        "paid_in_capital": 50.0,
        "gross_profit": 400.0,
        "revenue": 1000.0,
    }
    base.update(kwargs)
    return base


def test_f_score_is_none_without_a_prior_year() -> None:
    """Four of nine points are year-on-year changes. Scoring them as zero would
    mark every newly covered company as financially weak and push it out on a
    hard gate — a data gap reading as a finding."""
    assert piotroski_f_score(_year(), None) is None


def test_a_perfect_year_scores_nine() -> None:
    prior = _year(
        net_income=50.0,
        operating_cash_flow=60.0,
        debt_long_term=300.0,
        assets_current=250.0,
        gross_profit=300.0,
        revenue=900.0,
    )

    assert piotroski_f_score(_year(), prior) == 9


def test_issuing_equity_costs_the_dilution_point() -> None:
    prior = _year()
    diluted = _year(paid_in_capital=80.0)

    assert piotroski_f_score(diluted, prior) < piotroski_f_score(_year(), prior)


def test_a_missing_input_costs_its_point_not_the_score() -> None:
    """An unavailable comparison is not evidence of improvement."""
    current = _year()
    current["gross_profit"] = None

    score = piotroski_f_score(current, _year())

    assert score is not None
    assert 0 <= score <= 9


# --- US trailing twelve ------------------------------------------------------


def test_an_annual_duration_is_used_as_reported() -> None:
    """Summing four quarters compounds four roundings and four chances of a gap;
    when the filer states the year, that is the answer."""
    windows = [
        Duration(date(2025, 9, 29), date(2026, 9, 27), 400.0),
        Duration(date(2026, 6, 29), date(2026, 9, 27), 90.0),
    ]

    assert trailing_twelve(windows, period_end=date(2026, 9, 27)) == 400.0


def test_four_contiguous_quarters_are_summed() -> None:
    windows = [
        Duration(date(2025, 9, 29), date(2025, 12, 27), 10.0),
        Duration(date(2025, 12, 28), date(2026, 3, 28), 20.0),
        Duration(date(2026, 3, 29), date(2026, 6, 27), 30.0),
        Duration(date(2026, 6, 28), date(2026, 9, 27), 40.0),
    ]

    assert trailing_twelve(windows, period_end=date(2026, 9, 27)) == 100.0


def test_three_quarters_yield_nothing() -> None:
    """A short year is not a year with a hole: in an earnings yield it reads as a
    company a quarter less profitable than it is."""
    windows = [
        Duration(date(2025, 12, 28), date(2026, 3, 28), 20.0),
        Duration(date(2026, 3, 29), date(2026, 6, 27), 30.0),
        Duration(date(2026, 6, 28), date(2026, 9, 27), 40.0),
    ]

    assert trailing_twelve(windows, period_end=date(2026, 9, 27)) is None


def test_a_year_to_date_window_is_never_returned_as_a_year() -> None:
    """A 10-Q carries the quarter AND the year to date, both ending the same day.
    With no prior year to complete the arithmetic, the nine-month figure must not
    be handed back as if it were twelve."""
    windows = [
        Duration(date(2026, 6, 28), date(2026, 9, 27), 40.0),
        Duration(date(2025, 12, 28), date(2026, 9, 27), 190.0),
    ]

    assert trailing_twelve(windows, period_end=date(2026, 9, 27)) is None


def test_ltm_crosses_the_year_boundary_through_year_to_date_arithmetic() -> None:
    """SEC never reports Q4 as a quarter — the 10-K states the year instead — so
    a four-quarter chain cannot close across a fiscal year end. The route is
    ``YTD + prior FY - prior YTD``, which is the same arithmetic the cumulative
    BIST columns need.

    Half-year to 2026-06-30 is 60, FY2025 is 100, half-year to 2025-06-30 is 40:
    the twelve months to June 2026 are 120.
    """
    windows = [
        Duration(date(2026, 1, 1), date(2026, 6, 30), 60.0),
        Duration(date(2025, 1, 1), date(2025, 12, 31), 100.0),
        Duration(date(2025, 1, 1), date(2025, 6, 30), 40.0),
    ]

    assert trailing_twelve(windows, period_end=date(2026, 6, 30)) == 120.0


def test_the_year_to_date_route_needs_both_prior_windows() -> None:
    """Missing either one yields nothing rather than a figure short by a year's
    difference — which would read as a collapse or a boom that never happened."""
    without_prior_ytd = [
        Duration(date(2026, 1, 1), date(2026, 6, 30), 60.0),
        Duration(date(2025, 1, 1), date(2025, 12, 31), 100.0),
    ]
    without_prior_fy = [
        Duration(date(2026, 1, 1), date(2026, 6, 30), 60.0),
        Duration(date(2025, 1, 1), date(2025, 6, 30), 40.0),
    ]

    assert trailing_twelve(without_prior_ytd, period_end=date(2026, 6, 30)) is None
    assert trailing_twelve(without_prior_fy, period_end=date(2026, 6, 30)) is None


def test_an_instant_tolerates_a_few_days_of_calendar_drift() -> None:
    instants = {date(2026, 9, 25): 500.0}

    assert latest_instant(instants, period_end=date(2026, 9, 27)) == 500.0


def test_a_stale_balance_sheet_is_refused() -> None:
    """Pairing last quarter's equity with this quarter's earnings misstates the
    return on it."""
    instants = {date(2026, 6, 27): 500.0}

    assert latest_instant(instants, period_end=date(2026, 9, 27)) is None


# --- Availability ------------------------------------------------------------


def test_bist_availability_errs_late_not_early() -> None:
    """Assuming a statement was known too early manufactures foresight; assuming
    it was known too late costs a few weeks of signal. Only one is safe."""
    annual = bist_available_from(date(2025, 12, 31), donem_ay=12)
    interim = bist_available_from(date(2025, 6, 30), donem_ay=6)

    assert annual > date(2025, 12, 31)
    assert (annual - date(2025, 12, 31)).days >= 70
    assert (interim - date(2025, 6, 30)).days >= 49
    # The annual deadline is the longer one.
    assert (annual - date(2025, 12, 31)).days > (interim - date(2025, 6, 30)).days


# --- BIST mapping ------------------------------------------------------------


def test_flows_and_stocks_are_told_apart() -> None:
    """A balance treated as a flow is inflated fourfold; a flow treated as a
    balance is quartered. Both move a company several deciles."""
    assert bist_map.is_flow("3C") is True
    assert bist_map.is_flow("1BL") is False
    assert bist_map.role_for("3C") == "revenue"
    assert bist_map.role_for("1BL") == "assets"
    assert bist_map.role_for("9ZZ") is None


def test_operating_income_is_the_operating_line_not_the_net_one() -> None:
    """3DF is FAALİYET KARI. 3H sits after investment and other income and is
    not EBIT — using it would overstate operating profitability."""
    assert bist_map.FLOW_CODES["3DF"] == "operating_income"
    assert "3H" not in bist_map.FLOW_CODES


def test_net_income_is_the_parents_share() -> None:
    """The parent's market capitalisation is a claim on 3Z, not on 3L."""
    assert bist_map.FLOW_CODES["3Z"] == "net_income"
    assert "3L" not in bist_map.FLOW_CODES


def test_bank_groups_are_explicitly_unsupported() -> None:
    """78 bank codes carry more than one meaning across chart-of-account
    revisions. Reading them by code would put a confident wrong number at the
    top of a ranking rather than leaving a gap."""
    assert bist_map.SUPPORTED_GROUP == "XI_29"
    assert {"UFRS", "UFRS_K"} == bist_map.UNSUPPORTED_GROUPS


# --- Reporting currency ------------------------------------------------------


def test_one_currency_is_chosen_per_company() -> None:
    """Trip.com files 546 facts in CNY and 224 in USD, the latter a convenience
    translation of part of the statement. Taking whichever unit each tag offered
    produced a 136% return on equity — a CNY numerator over a USD denominator."""
    facts = [{"unit": "CNY"}] * 546 + [{"unit": "USD"}] * 224 + [{"unit": "shares"}] * 100

    assert dominant_currency(facts) == "CNY"


def test_usd_wins_a_tie() -> None:
    """A US-listed filer reporting in dollars is directly comparable to the rest
    of the universe."""
    assert dominant_currency([{"unit": "USD"}, {"unit": "EUR"}]) == "USD"


def test_share_and_per_share_units_are_not_currencies() -> None:
    assert dominant_currency([{"unit": "shares"}] * 50 + [{"unit": "EUR"}]) == "EUR"
    assert dominant_currency([{"unit": "USD/shares"}] * 50 + [{"unit": "EUR"}]) == "EUR"


def test_a_company_with_no_monetary_facts_defaults_to_usd() -> None:
    assert dominant_currency([{"unit": "shares"}]) == "USD"


# --- Series integrity --------------------------------------------------------


def test_a_continuous_series_is_usable_from_its_start() -> None:
    sessions = [date(2020, 1, 6) + timedelta(days=7 * offset) for offset in range(20)]

    assessed = assess(sessions)

    assert assessed is not None
    assert assessed.usable_from == sessions[0]
    assert assessed.break_count == 0
    assert assessed.is_recycled is False


def test_a_reassigned_ticker_is_cut_at_its_last_break() -> None:
    """Only the segment after the last delisting belongs to the company trading
    under this ticker now."""
    old = [date(2016, 1, 4), date(2016, 2, 1), date(2016, 3, 1)]
    new = [date(2023, 5, 1), date(2023, 5, 8), date(2023, 5, 15)]

    assessed = assess(old + new)

    assert assessed is not None
    assert assessed.series_from == date(2016, 1, 4)
    assert assessed.usable_from == date(2023, 5, 1)
    assert assessed.break_count == 1
    assert assessed.is_recycled is True


def test_a_short_gap_is_not_a_break() -> None:
    """Halts, holidays and thin small caps produce gaps of days; cutting on
    those would throw away real history."""
    sessions = [date(2024, 1, 2), date(2024, 2, 20), date(2024, 3, 1)]

    assessed = assess(sessions)

    assert assessed is not None
    assert assessed.break_count == 0
    assert assessed.usable_from == date(2024, 1, 2)
    assert assessed.max_gap_days < BREAK_GAP_DAYS


def test_an_empty_series_has_no_verdict() -> None:
    """Returning zeroes would let a caller treat an unpriced symbol as checked
    and clean."""
    assert assess([]) is None
