"""F9 — forward calls on individual funds, and the record that scores them.

The forecast itself is a model's opinion; what is testable is the machinery that
makes it falsifiable. These tests pin down three things the surface depends on:

* a call is judged against CASH, not against zero — a fund that rose 20% while
  deposits paid 40% lost the comparison that matters;
* a horizon that has not elapsed leaves the row unscored, so "not yet knowable"
  can never be counted as "wrong";
* "uncertain" is only right when the outcome really was a draw, so it cannot
  become the dominant answer.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from market_data_svc.tefas_funds import forecast_service, forecasting

pytestmark = pytest.mark.unit


# --- What "right" means -----------------------------------------------------


def test_a_call_is_judged_against_cash_not_against_zero() -> None:
    """The whole point of the direction vocabulary.

    Twenty percent is a gain and a defeat at the same time when the deposit
    account paid forty, and a scoreboard that scored the gain would report the
    method as working while the operator lost real money.
    """
    assert not forecasting.judge("nakdi_yener", realised_pct=20.0, cash_pct=40.0, inflation_pct=35.0)
    assert forecasting.judge("nakdi_yener", realised_pct=52.0, cash_pct=40.0, inflation_pct=35.0)


def test_lagging_cash_is_scored_the_same_way_in_reverse() -> None:
    assert forecasting.judge("geride_kalir", realised_pct=12.0, cash_pct=40.0, inflation_pct=35.0)
    assert not forecasting.judge("geride_kalir", realised_pct=61.0, cash_pct=40.0, inflation_pct=35.0)


def test_beating_inflation_is_a_separate_bar_from_beating_the_deposit() -> None:
    """They are not the same call, and in this market they diverge: a fund can
    clear inflation and still lose to the deposit account."""
    assert forecasting.judge("enflasyonu_yener", realised_pct=38.0, cash_pct=40.0, inflation_pct=35.0)
    assert not forecasting.judge("enflasyonu_yener", realised_pct=30.0, cash_pct=40.0, inflation_pct=35.0)


def test_uncertain_is_right_only_when_the_outcome_really_was_a_draw() -> None:
    """Otherwise "belirsiz" would be the dominant strategy: always safe, never
    wrong, and the scoreboard would stop meaning anything."""
    assert forecasting.judge("belirsiz", realised_pct=40.2, cash_pct=40.0, inflation_pct=35.0)
    assert not forecasting.judge("belirsiz", realised_pct=61.0, cash_pct=40.0, inflation_pct=35.0)
    assert not forecasting.judge("belirsiz", realised_pct=5.0, cash_pct=40.0, inflation_pct=35.0)


def test_a_hair_of_drift_does_not_flip_a_verdict() -> None:
    """Two tenths of a point is measurement noise, not a correct call."""
    assert not forecasting.judge("nakdi_yener", realised_pct=40.2, cash_pct=40.0, inflation_pct=35.0)


def test_a_call_cannot_be_scored_without_the_yardstick_it_named() -> None:
    """Absent benchmark => not scored as right. Silence is not confirmation."""
    assert not forecasting.judge("nakdi_yener", realised_pct=99.0, cash_pct=None, inflation_pct=None)
    assert not forecasting.judge("enflasyonu_yener", realised_pct=99.0, cash_pct=40.0, inflation_pct=None)


def test_an_unknown_direction_is_never_counted_as_a_hit() -> None:
    assert not forecasting.judge("yukselir", realised_pct=99.0, cash_pct=1.0, inflation_pct=1.0)


# --- The arithmetic ---------------------------------------------------------


def test_the_cash_yardstick_is_prorated_to_the_days_actually_elapsed() -> None:
    """A three-month call is not judged against a full year of deposit interest."""
    quarter = forecasting.cash_return_pct(annual_rate_pct=40.0, days=92)
    assert quarter is not None
    assert 8.0 < quarter < 9.5
    year = forecasting.cash_return_pct(annual_rate_pct=40.0, days=365)
    assert year == pytest.approx(40.0, abs=0.01)


def test_a_missing_deposit_rate_yields_no_yardstick_rather_than_zero() -> None:
    """Zero would silently turn every positive return into a win."""
    assert forecasting.cash_return_pct(annual_rate_pct=None, days=365) is None


def test_a_zero_base_price_is_refused_rather_than_dividing() -> None:
    assert forecasting.realised_return_pct(base_price=0.0, later_price=5.0) is None
    assert forecasting.realised_return_pct(base_price=4.0, later_price=5.0) == pytest.approx(25.0)


# --- What gets stored -------------------------------------------------------


_ANALYSIS = {
    "candidates": [
        {
            "fon_kodu": "AAK",
            "rank": 1,
            "conviction": "high",
            "evidence_basis": ["flows", "regulatory"],
            "case": "Taking money in while its category loses it.",
            "kisa_vade": "nakdi_yener",
            "orta_vade": "nakdi_yener",
            "uzun_vade": "belirsiz",
        }
    ]
}
_NOW = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
_PRICES = {"AAK": (date(2026, 8, 29), 4.25)}


def test_one_fund_becomes_three_rows_one_per_horizon() -> None:
    """They come due on three different dates and resolve independently; stored
    together, the short call could not settle until the long one did."""
    rows = forecast_service.rows_for_storage(
        _ANALYSIS, now=_NOW, prices=_PRICES, backend="claude", model="opus", prompt_version="v1"
    )
    assert [row["ufuk"] for row in rows] == ["kisa", "orta", "uzun"]
    assert {row["fon_kodu"] for row in rows} == {"AAK"}


def test_the_price_the_call_was_made_at_is_frozen_into_every_row() -> None:
    """Re-deriving it at scoring time would rebase the call onto a price it was
    never made at — and TEFAS does revise a published NAV."""
    rows = forecast_service.rows_for_storage(
        _ANALYSIS, now=_NOW, prices=_PRICES, backend=None, model=None, prompt_version=None
    )
    assert all(row["baz_fiyat"] == 4.25 for row in rows)
    assert all(row["baz_tarih"] == date(2026, 8, 29) for row in rows)


def test_a_fund_with_no_stored_price_is_still_logged_but_unpriceable() -> None:
    """Kept visible rather than dropped: a call made and never scorable is a
    fact about the run, and dropping it would quietly flatter the hit rate."""
    rows = forecast_service.rows_for_storage(
        _ANALYSIS, now=_NOW, prices={}, backend=None, model=None, prompt_version=None
    )
    assert len(rows) == 3
    assert all(row["baz_fiyat"] is None for row in rows)


def test_the_evidence_the_model_cited_is_stored_with_the_call() -> None:
    """So a later review can ask which kinds of evidence actually predicted
    anything, rather than only whether the model as a whole was right."""
    rows = forecast_service.rows_for_storage(
        _ANALYSIS, now=_NOW, prices=_PRICES, backend=None, model=None, prompt_version=None
    )
    assert rows[0]["dayanak"] == "flows,regulatory"


def test_a_candidate_without_a_fund_code_is_skipped() -> None:
    rows = forecast_service.rows_for_storage(
        {"candidates": [{"rank": 1, "kisa_vade": "nakdi_yener"}]},
        now=_NOW,
        prices=_PRICES,
        backend=None,
        model=None,
        prompt_version=None,
    )
    assert rows == []


def test_every_horizon_has_a_settlement_date_and_the_short_one_is_not_immediate() -> None:
    """A call marked wrong before its own period has run would be measuring
    noise, so each horizon settles at the FAR end of the range it stated."""
    assert set(forecasting.HORIZON_DAYS) == {"kisa", "orta", "uzun"}
    assert forecasting.HORIZON_DAYS["kisa"] >= 90
    assert forecasting.HORIZON_DAYS["orta"] > forecasting.HORIZON_DAYS["kisa"]
    assert forecasting.HORIZON_DAYS["uzun"] > forecasting.HORIZON_DAYS["orta"]


# --- The per-fund read writing into the same log ----------------------------


_OUTLOOK = {
    "fon_kodu": "TP2",
    "kisa_vade": {"stance": "beats_cash", "conviction": "moderate", "drivers": ["rate path"], "reasoning": "x"},
    "orta_vade": {"stance": "matches_cash", "conviction": "weak", "drivers": [], "reasoning": "y"},
    "uzun_vade": {"stance": "insufficient", "conviction": "insufficient", "drivers": [], "reasoning": "z"},
}


def test_a_declined_horizon_produces_no_call() -> None:
    """ "The data does not support a view" is a refusal, not a prediction.

    Logging it would let a model that declines to answer collect hits from the
    tie band — the one way to score well without saying anything.
    """
    rows = forecast_service.rows_from_outlook(
        _OUTLOOK, fon_kodu="TP2", now=_NOW, price=_PRICES["AAK"], backend=None, model=None, prompt_version=None
    )
    assert [row["ufuk"] for row in rows] == ["kisa", "orta"]


def test_a_peer_relative_standing_is_not_turned_into_a_cash_call() -> None:
    """ "mixed" means ahead of peers but behind cash, or the reverse. Mapping it
    to either direction would invent a claim the read did not make."""
    rows = forecast_service.rows_from_outlook(
        {"kisa_vade": {"stance": "mixed", "conviction": "weak", "reasoning": "q"}},
        fon_kodu="TP2",
        now=_NOW,
        price=None,
        backend=None,
        model=None,
        prompt_version=None,
    )
    assert rows == []


def test_the_read_stores_a_draw_apart_from_a_non_call() -> None:
    """Graded identically, stored differently: the board saying "no call" and
    the read predicting a draw are different claims about the world."""
    rows = forecast_service.rows_from_outlook(
        _OUTLOOK, fon_kodu="TP2", now=_NOW, price=None, backend=None, model=None, prompt_version=None
    )
    directions = {row["ufuk"]: row["yon"] for row in rows}
    assert directions == {"kisa": "nakdi_yener", "orta": "nakde_esit"}
    assert forecasting.judge("nakde_esit", realised_pct=40.2, cash_pct=40.0, inflation_pct=35.0)
    assert not forecasting.judge("nakde_esit", realised_pct=61.0, cash_pct=40.0, inflation_pct=35.0)


def test_the_reads_calls_are_tagged_as_coming_from_the_fund_page() -> None:
    """The two methods could easily have different hit rates; merged into one
    number, a good one would hide a bad one."""
    rows = forecast_service.rows_from_outlook(
        _OUTLOOK, fon_kodu="TP2", now=_NOW, price=None, backend=None, model=None, prompt_version=None
    )
    assert {row["kaynak"] for row in rows} == {forecast_service.SOURCE_FUND}
    board = forecast_service.rows_for_storage(
        _ANALYSIS, now=_NOW, prices=_PRICES, backend=None, model=None, prompt_version=None
    )
    assert {row["kaynak"] for row in board} == {forecast_service.SOURCE_BOARD}


def test_the_read_stores_its_drivers_not_the_funds_record() -> None:
    """What moves the exposure over the horizon — the one thing the schema lets
    a horizon view rest on."""
    rows = forecast_service.rows_from_outlook(
        _OUTLOOK, fon_kodu="TP2", now=_NOW, price=None, backend=None, model=None, prompt_version=None
    )
    assert rows[0]["dayanak"] == "rate path"
    assert rows[1]["dayanak"] is None
