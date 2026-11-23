"""F10 — what the universe did on its last session.

The daily move is the one figure this lane had no answer for: every other
measure trails a month or more. It is derived from the two most recent stored
prices rather than fetched, and the formula was verified against TEFAS's own
``gunlukGetiri`` field on three funds — 0.1313%, 0.8102% and 0.5842%, exact to
four decimals.

Two things these tests pin down. A day is only meaningful against the day's
alternative, and cash pays on calendar days while a fund does not — so a Monday
must be compared against three days of deposit interest, not one. And the view
must never become a leaderboard: it reports what moved, and the module keeps no
notion of a "best" fund.
"""

from __future__ import annotations

from datetime import date

import pytest
from market_data_svc.tefas_funds import day

pytestmark = pytest.mark.unit


def _row(code: str, move: float, *, kategori: str = "Hisse Senedi Şemsiye Fonu") -> dict[str, object]:
    return {
        "fon_kodu": code,
        "fon_unvan": f"{code} FONU",
        "kategori": kategori,
        "seans": date(2026, 9, 3),
        "onceki_seans": date(2026, 9, 2),
        "gunluk_getiri_pct": move,
        "fiyat": 10.0,
        "portfoy_buyukluk": 1_000_000.0,
    }


# --- The day's alternative ---------------------------------------------------


def test_cash_is_prorated_over_calendar_days_not_sessions() -> None:
    """A Monday session follows Friday's by three calendar days, and a deposit
    account was paid for all three. Comparing it against one day of interest
    would flatter every fund every week."""
    one = day.cash_day_pct(annual_rate_pct=40.0, days=1)
    three = day.cash_day_pct(annual_rate_pct=40.0, days=3)
    assert one is not None and three is not None
    assert three == pytest.approx(one * 3, rel=0.01)


def test_a_missing_deposit_rate_yields_no_line_rather_than_zero() -> None:
    """Zero would claim cash earned nothing, which is the one thing it never
    does in this market."""
    assert day.cash_day_pct(annual_rate_pct=None, days=1) is None


def test_the_weekend_span_is_measured_from_the_two_sessions() -> None:
    assert day.elapsed_days(date(2026, 8, 28), date(2026, 8, 31)) == 3
    assert day.elapsed_days(None, date(2026, 8, 31)) == 0


# --- Breadth and medians -----------------------------------------------------


def test_breadth_counts_risers_and_fallers_separately_from_the_median() -> None:
    """A median near zero with almost everything falling is a different day
    than one with everything flat, and only the counts tell them apart."""
    rows = [_row("A", 2.0), _row("B", -0.1), _row("C", -0.2), _row("D", -0.3)]
    out = day.summarise(rows, deposit_rate_pct=40.0)
    assert out["yukselen"] == 1
    assert out["dusen"] == 3
    assert out["medyan_pct"] == pytest.approx(-0.15)


def test_a_category_with_too_few_members_gets_no_median() -> None:
    """Below a handful the median describes two funds, not the category."""
    rows = [_row(f"F{i}", 1.0, kategori="Karma Şemsiye Fonu") for i in range(3)]
    rows += [_row(f"G{i}", 1.0) for i in range(6)]
    out = day.summarise(rows, deposit_rate_pct=40.0)
    names = {c["kategori"] for c in out["kategoriler"]}
    assert "Karma Şemsiye Fonu" not in names
    assert "Hisse Senedi Şemsiye Fonu" in names


def test_categories_are_ordered_by_how_they_did_not_by_size() -> None:
    rows = [_row(f"A{i}", -1.0, kategori="Kıymetli Madenler Şemsiye Fonu") for i in range(6)]
    rows += [_row(f"B{i}", 0.5, kategori="Para Piyasası Şemsiye Fonu") for i in range(6)]
    out = day.summarise(rows, deposit_rate_pct=40.0)
    assert [c["kategori"] for c in out["kategoriler"]][0] == "Para Piyasası Şemsiye Fonu"


def test_the_movers_are_the_extremes_of_the_same_set_both_ways() -> None:
    rows = [_row("UP", 5.0), _row("MID", 0.0), _row("DOWN", -4.0)]
    out = day.summarise(rows, deposit_rate_pct=40.0)
    assert out["yukselenler"][0]["fon_kodu"] == "UP"
    assert out["dusenler"][0]["fon_kodu"] == "DOWN"


def test_an_empty_session_answers_with_zeroes_rather_than_failing() -> None:
    """Cold start: the ingest cycle has not run. The page should say there is
    nothing yet, not error."""
    out = day.summarise([], deposit_rate_pct=40.0)
    assert out["fon_sayisi"] == 0
    assert out["seans"] is None


def test_the_view_carries_no_ranking_of_which_fund_is_good() -> None:
    """A single session is the noisiest possible version of past return, and
    past return does not persist in this data. The module must not grow a
    "best fund" field for the page to render as a recommendation."""
    out = day.summarise([_row("A", 2.0), _row("B", -1.0)], deposit_rate_pct=40.0)
    assert not {"en_iyi", "best", "oneri", "pick"} & set(out)
