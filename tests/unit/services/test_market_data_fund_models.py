"""F7 — ready-made fund mixes.

Almost every test here guards a rule that exists because of this lane's own
research. Persistence was measured over five years and there is none, so "take
the best five" is the one construction that is not available — and the tests
have to prove the builder does not quietly do it anyway.
"""

from __future__ import annotations

from typing import Any

import pytest
from market_data_svc.tefas_funds import model_portfolios as mp

pytestmark = pytest.mark.unit

CASH = "Para Piyasası Şemsiye Fonu"
EQUITY = "Hisse Senedi Şemsiye Fonu"
FREE = "Serbest Şemsiye Fonu"


def _fund(code: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "fon_kodu": code,
        "fon_unvan": f"{code} FONU",
        "kategori": CASH,
        "kurucu_unvan": f"{code} PORTFÖY",
        "risk_degeri": 2,
        "portfoy_buyukluk": 1_000_000_000.0,
        "seans_sayisi": 500,
        "vol_1y_pct": 1.5,
        "max_dd_1y_pct": 0.0,
        "reel_getiri_1y": 15.0,
        "mevduat_farki_1y": 7.0,
        "kategori_yenilen_ay": 12,
        "kategori_ay_sayisi": 24,
    }
    base.update(overrides)
    return base


# --- Eligibility ------------------------------------------------------------


def test_manager_discretion_categories_receive_no_weight() -> None:
    """383 free funds run volatilities from 1.1% to 311%, so the category
    median describes none of them. A weight cannot be assigned to a label that
    means "the manager decides" — even though this excludes the single largest
    category by assets."""
    assert FREE not in mp.CATEGORY_ROLES
    assert not mp.eligible(_fund("XXX", kategori=FREE))
    assert all(FREE not in goal.weights for goal in mp.GOALS)


def test_a_fund_too_small_to_hold_is_excluded() -> None:
    """A liquidity floor, not a quality one: a fund of a few million lira can
    close, and a model portfolio should not point at one."""
    assert not mp.eligible(_fund("SML", portfoy_buyukluk=1_000_000.0))


def test_a_fund_without_a_year_of_history_is_excluded() -> None:
    assert not mp.eligible(_fund("NEW", seans_sayisi=30))


def test_a_fund_with_no_measured_volatility_is_excluded() -> None:
    """It cannot be checked against the goal it would be placed in."""
    assert not mp.eligible(_fund("UNM", vol_1y_pct=None))


# --- Selection --------------------------------------------------------------


def test_past_return_does_not_select_outside_the_persistent_categories() -> None:
    """The rule the research forces. In equity funds last quarter's winners went
    on to underperform, so a spectacular record must not pull a fund in."""
    goal = mp.Goal(key="t", per_category=1, weights={EQUITY: 100.0})
    star = _fund("STAR", kategori=EQUITY, reel_getiri_1y=900.0, portfoy_buyukluk=1e8)
    big = _fund("BIG", kategori=EQUITY, reel_getiri_1y=-20.0, portfoy_buyukluk=9e9)
    picks, _ = mp.build(goal, [star, big])
    assert [p.fon_kodu for p in picks] == ["BIG"]
    assert picks[0].secim_gerekcesi == "size_only"


def test_consistency_selects_where_standing_was_measured_to_persist() -> None:
    """Money-market standing persisted in 29 of 29 periods, and it persists
    because the differentiator there is the cost structure. Consistency is the
    closest thing to a fee schedule this data has."""
    goal = mp.Goal(key="t", per_category=1, weights={CASH: 100.0})
    consistent = _fund("CON", kategori_yenilen_ay=24, kategori_ay_sayisi=24, portfoy_buyukluk=1e8)
    bigger = _fund("BIG", kategori_yenilen_ay=4, kategori_ay_sayisi=24, portfoy_buyukluk=9e9)
    picks, _ = mp.build(goal, [consistent, bigger])
    assert [p.fon_kodu for p in picks] == ["CON"]
    assert picks[0].secim_gerekcesi == "consistency_and_size"


def test_no_manager_takes_more_than_two_slots() -> None:
    """So one firm's operational problem is not the entire portfolio."""
    goal = mp.Goal(key="t", per_category=4, weights={CASH: 100.0})
    same = [_fund(f"F{i}", kurucu_unvan="TEK PORTFÖY") for i in range(4)]
    picks, _ = mp.build(goal, same)
    assert len(picks) == 2


def test_weights_are_split_evenly_inside_a_category() -> None:
    goal = mp.Goal(key="t", per_category=2, weights={CASH: 50.0})
    picks, _ = mp.build(goal, [_fund("A"), _fund("B", kurucu_unvan="B PORTFÖY")])
    assert [p.agirlik_pct for p in picks] == [25.0, 25.0]


def test_an_unfillable_category_is_reported_short_not_redistributed() -> None:
    """Silently spreading its weight would present a DIFFERENT portfolio under
    the same name."""
    goal = mp.Goal(key="t", per_category=2, weights={CASH: 60.0, EQUITY: 40.0})
    picks, achieved = mp.build(goal, [_fund("A")])
    assert achieved == {CASH: 60.0, EQUITY: 0.0}
    assert sum(p.agirlik_pct for p in picks) == pytest.approx(60.0)


# --- Profile ----------------------------------------------------------------


def test_the_category_median_travels_beside_the_mix_return() -> None:
    """The gap between them is the selection effect, and it is enormous: the
    growth mix reads +49pp real while its equity category's median member was
    2.6pp below inflation. Publishing only the first would present that accident
    as the allocation's merit.
    """
    picks = [
        mp.Pick(
            fon_kodu="A",
            fon_unvan=None,
            kategori=EQUITY,
            kurucu_unvan=None,
            agirlik_pct=100.0,
            risk_degeri=6,
            vol_1y_pct=21.0,
            max_dd_1y_pct=-12.0,
            reel_getiri_1y=200.0,
            mevduat_farki_1y=190.0,
            tutarlilik=None,
            secim_gerekcesi="size_only",
        )
    ]
    profile = mp.profile(picks, {EQUITY: {"reel_getiri_1y": -2.6, "mevduat_farki_1y": -10.9}})
    assert profile.reel_getiri_1y == pytest.approx(200.0)
    assert profile.medyan_reel_getiri_1y == pytest.approx(-2.6)


def test_volatility_is_reported_as_an_upper_bound() -> None:
    """A weighted mean of the parts' volatility, not the mix's own: the parts do
    not move together, so the real figure is lower. Stated as a bound rather
    than computed from a covariance matrix, which would be the optimisation this
    builder deliberately does not do."""
    picks = [
        mp.Pick("A", None, CASH, None, 50.0, 2, 2.0, -1.0, None, None, None, "size_only"),
        mp.Pick("B", None, EQUITY, None, 50.0, 6, 20.0, -10.0, None, None, None, "size_only"),
    ]
    profile = mp.profile(picks, {})
    assert profile.volatilite_ust_sinir == pytest.approx(11.0)
    assert profile.en_derin_dusus_ust_sinir == pytest.approx(-5.5)


def test_a_constituent_missing_a_figure_does_not_vote() -> None:
    picks = [
        mp.Pick("A", None, CASH, None, 50.0, 2, 2.0, None, None, None, None, "size_only"),
        mp.Pick("B", None, CASH, None, 50.0, 2, None, None, None, None, None, "size_only"),
    ]
    assert mp.profile(picks, {}).volatilite_ust_sinir == pytest.approx(2.0)


# --- Goals ------------------------------------------------------------------


def test_every_goal_allocates_only_to_categories_with_a_role() -> None:
    for goal in mp.GOALS:
        assert set(goal.weights) <= set(mp.CATEGORY_ROLES), goal.key


def test_every_goal_sums_to_one_hundred() -> None:
    for goal in mp.GOALS:
        assert sum(goal.weights.values()) == pytest.approx(100.0), goal.key


def test_the_goals_are_stated_as_objectives_not_risk_levels() -> None:
    """The operator asked for goals rather than a 1-7 risk ladder, because in
    this market the question is what the money is being protected against."""
    assert {g.key for g in mp.GOALS} == {
        "enflasyondan_koru",
        "mevduati_yen",
        "uzun_vadeli_buyume",
    }


def test_a_fund_that_does_not_behave_like_its_category_is_left_out() -> None:
    """Katılım spans money-market-like funds at 1.4% volatility and gold
    participation funds at 27.3%. Selecting on size alone put a gold fund into
    the sleeve meant to be the calm part of the mix, and the stated weights then
    described a risk profile the portfolio did not have.

    This is a risk filter, not a return one: it asks whether the fund behaves
    like its category, never whether it performed well.
    """
    participation = "Katılım Şemsiye Fonu"
    goal = mp.Goal(key="t", per_category=1, weights={participation: 100.0})
    calm = [_fund(f"C{i}", kategori=participation, vol_1y_pct=1.5, portfoy_buyukluk=1e8 + i) for i in range(3)]
    gold_like = _fund("GOLD", kategori=participation, vol_1y_pct=27.3, portfoy_buyukluk=9e9, kurucu_unvan="G PORTFÖY")
    picks, _ = mp.build(goal, [*calm, gold_like])
    assert [p.fon_kodu for p in picks] != ["GOLD"], "the biggest fund was picked despite being out of character"
    assert picks[0].vol_1y_pct == pytest.approx(1.5)


def test_the_character_filter_does_not_fire_where_the_category_is_uniform() -> None:
    """A category whose members all behave alike must not lose its largest fund
    to a filter meant for a heterogeneous one."""
    goal = mp.Goal(key="t", per_category=1, weights={CASH: 100.0})
    funds = [_fund(f"F{i}", vol_1y_pct=1.5, portfoy_buyukluk=1e8 * (i + 1)) for i in range(3)]
    picks, _ = mp.build(goal, funds)
    assert picks[0].fon_kodu == "F2"
