"""F6 — hand-entered holdings.

The valuation is arithmetic; everything worth testing is a refusal. A holding
whose fund has split since purchase has a stale unit count, and computing a
return from it produces a plausible, completely wrong number — which is worse
than a gap, because nothing about it looks wrong.
"""

from __future__ import annotations

from datetime import date

import pytest
from market_data_svc.tefas_funds.holdings import summarise, value_holding, weights

pytestmark = pytest.mark.unit


def _hold(**overrides: object) -> object:
    base: dict[str, object] = {
        "holding_id": 1,
        "fon_kodu": "AAV",
        "adet": 100.0,
        "birim_maliyet": 50.0,
        "alim_tarihi": date(2026, 1, 1),
        "son_fiyat": 60.0,
        "son_seans": date(2026, 7, 1),
        "deposit_rate_pct": 40.0,
    }
    base.update(overrides)
    return value_holding(**base)  # type: ignore[arg-type]


# --- Valuation --------------------------------------------------------------


def test_a_holding_is_valued_at_the_latest_stored_price() -> None:
    v = _hold()
    assert v.maliyet == pytest.approx(5000.0)
    assert v.deger == pytest.approx(6000.0)
    assert v.getiri_pct == pytest.approx(20.0)


def test_the_cash_comparison_uses_the_actual_holding_period() -> None:
    """The operator bought on a specific day, so a trailing-window figure would
    answer a different question. Six months at 40%/yr is about 18.3%."""
    v = _hold()
    assert v.gun_sayisi == 181
    assert v.nakit_deger is not None
    assert v.nakit_deger == pytest.approx(5000.0 * 1.40 ** (181 / 365.0), rel=1e-6)
    # Up 20% nominally, and still behind a deposit account.
    assert v.nakit_farki is not None and v.nakit_farki > 0


def test_a_nominal_gain_can_be_a_loss_against_cash() -> None:
    """The whole reason this view exists: 21% since January is a loss when a
    deposit account paid more over the same days."""
    v = _hold(son_fiyat=52.0)  # +4% nominal
    assert v.getiri_pct == pytest.approx(4.0)
    assert v.nakit_farki is not None
    assert v.nakit_farki < 0


def test_no_deposit_rate_means_no_cash_comparison_rather_than_a_zero_one() -> None:
    v = _hold(deposit_rate_pct=None)
    assert v.nakit_deger is None
    assert v.nakit_farki is None
    # The nominal figures still stand.
    assert v.getiri_pct == pytest.approx(20.0)


def test_a_fund_with_no_stored_price_is_not_valued_at_cost() -> None:
    v = _hold(son_fiyat=None, son_seans=None)
    assert v.deger is None
    assert v.getiri_pct is None
    assert v.maliyet == pytest.approx(5000.0)


# --- Splits -----------------------------------------------------------------


def test_a_split_after_purchase_withholds_the_valuation() -> None:
    """TEFAS restates unit counts — once at ten thousand to one. The recorded
    quantity is then no longer what the operator owns, and every figure derived
    from it would be wrong while looking entirely plausible."""
    v = _hold(split_dates=frozenset({date(2026, 3, 1)}))
    assert v.bolunme_var is True
    assert v.deger is None
    assert v.getiri_pct is None
    # Cost still stands: that is what was actually spent.
    assert v.maliyet == pytest.approx(5000.0)


def test_a_split_before_purchase_does_not_block_anything() -> None:
    """The unit count was recorded after the restatement, so it is current."""
    v = _hold(split_dates=frozenset({date(2025, 6, 1)}))
    assert v.bolunme_var is False
    assert v.deger == pytest.approx(6000.0)


# --- The book ---------------------------------------------------------------


def test_totals_exclude_what_could_not_be_valued_and_say_how_many() -> None:
    """Mixing a real value with a missing one would make the total quietly
    wrong; the count travels so the page can say the total is partial."""
    book = [
        _hold(holding_id=1),
        _hold(holding_id=2, son_fiyat=None, son_seans=None),
        _hold(holding_id=3, split_dates=frozenset({date(2026, 3, 1)})),
    ]
    summary = summarise(book)  # type: ignore[arg-type]
    assert summary.pozisyon == 3
    assert summary.degerlenemeyen == 2
    assert summary.toplam_deger == pytest.approx(6000.0)
    # Cost covers every position, including the two that cannot be valued.
    assert summary.toplam_maliyet == pytest.approx(15000.0)


def test_an_unvaluable_holding_has_no_weight_rather_than_a_zero_one() -> None:
    """Zero would say it is a negligible part of the book. Its size is unknown."""
    book = [_hold(holding_id=1), _hold(holding_id=2, son_fiyat=None, son_seans=None)]
    assigned = weights(book)  # type: ignore[arg-type]
    assert assigned == {1: pytest.approx(100.0)}
    assert 2 not in assigned


def test_weights_are_shares_of_the_valued_book() -> None:
    book = [_hold(holding_id=1), _hold(holding_id=2, adet=300.0)]
    assigned = weights(book)  # type: ignore[arg-type]
    assert assigned[1] == pytest.approx(25.0)
    assert assigned[2] == pytest.approx(75.0)


def test_an_empty_book_summarises_to_nothing_rather_than_zero_return() -> None:
    summary = summarise([])
    assert summary.pozisyon == 0
    assert summary.toplam_deger is None
    assert summary.toplam_getiri_pct is None


def test_the_valued_cost_is_reported_separately_from_the_total_cost() -> None:
    """Otherwise the page shows a total value and a total cost that do not
    reconcile with the profit figure printed beside them — a reader subtracting
    one from the other gets a different answer, and neither is labelled."""
    book = [_hold(holding_id=1), _hold(holding_id=2, split_dates=frozenset({date(2026, 3, 1)}))]
    summary = summarise(book)  # type: ignore[arg-type]
    assert summary.toplam_maliyet == pytest.approx(10000.0)
    assert summary.degerlenen_maliyet == pytest.approx(5000.0)
    # The profit figure reconciles against the VALUED cost, and now that is
    # visible rather than implied.
    assert summary.toplam_deger is not None and summary.toplam_kar_zarar is not None
    assert summary.toplam_deger - summary.degerlenen_maliyet == pytest.approx(summary.toplam_kar_zarar)
