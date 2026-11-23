"""F1 — the fund measurements, and the four things they refuse to answer.

Most of these guard a refusal rather than a calculation, because a refusal is
what a pipeline loses first: a null that becomes a zero one join later reads as
a real measurement and nothing downstream can tell the difference.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from market_data_svc.tefas_funds import analytics
from market_data_svc.tefas_funds.analytics import Session

pytestmark = pytest.mark.unit


def _wobbly(annual_growth: float, sessions: int = 300, noise: float = 0.0009) -> list[float]:
    """A price path that grows at ``annual_growth`` with a real day-to-day wobble.

    A perfectly smooth path has no volatility, which is not what any fund looks
    like and would exercise the degenerate branch rather than the intended one.
    """
    step = annual_growth ** (1 / 252)
    prices = [100.0]
    for i in range(1, sessions):
        prices.append(prices[-1] * step * (1.0 + (noise if i % 2 else -noise)))
    return prices


def _series(
    prices: list[float],
    *,
    units: list[float] | None = None,
    start: date = date(2026, 1, 1),
    investors: list[int] | None = None,
) -> list[Session]:
    out: list[Session] = []
    for i, price in enumerate(prices):
        unit = units[i] if units else 1000.0
        out.append(
            Session(
                tarih=start + timedelta(days=i),
                fiyat=price,
                pay_adedi=unit,
                portfoy_buyukluk=price * unit,
                yatirimci_sayisi=investors[i] if investors else 100,
            )
        )
    return out


# --- Splits ----------------------------------------------------------------


def test_a_split_is_detected_from_the_unchanged_fund_value() -> None:
    """TKM, 2022-11-28: price to 0.0001 of itself, units up 9108-fold, value flat.

    The test is on the product of the two ratios, which a split leaves at 1
    while neither ratio stays anywhere near it.
    """
    series = _series([100.0, 0.01], units=[1000.0, 10_000_000.0])
    found = analytics.detect_splits(series)
    assert len(found) == 1
    assert found[0].tarih == date(2026, 1, 2)
    assert found[0].carpan == pytest.approx(10_000.0)


def test_a_large_subscription_is_not_a_split() -> None:
    """Units doubling while price holds is money arriving, and must be counted."""
    series = _series([100.0, 100.5], units=[1000.0, 2000.0])
    assert analytics.detect_splits(series) == []


def test_a_crash_is_not_a_split() -> None:
    """Price halving while units hold is a loss, not a restatement."""
    series = _series([100.0, 50.0], units=[1000.0, 1000.0])
    assert analytics.detect_splits(series) == []


# --- Flow ------------------------------------------------------------------


def test_flow_is_units_bought_valued_at_the_session_price() -> None:
    series = _series([10.0, 10.0, 10.0], units=[1000.0, 1500.0, 1500.0])
    flow = analytics.net_flow(series, splits=set())
    assert flow.net_akis == pytest.approx(5000.0)
    assert flow.bolunme_var is False


def test_flow_is_separated_from_what_the_price_did() -> None:
    """A fund that doubles in price on unchanged units took in nothing."""
    series = _series([10.0, 20.0], units=[1000.0, 1000.0])
    assert analytics.net_flow(series, splits=set()).net_akis == pytest.approx(0.0)


def test_flow_across_a_split_is_null_not_zero() -> None:
    """Zero would assert no money moved. The truth is the question cannot be
    answered from a unit series that was restated mid-window."""
    series = _series([100.0, 0.01, 0.01], units=[1000.0, 10_000_000.0, 10_000_000.0])
    splits = {s.tarih for s in analytics.detect_splits(series)}
    flow = analytics.net_flow(series, splits=splits)
    assert flow.net_akis is None
    assert flow.bolunme_var is True


def test_investor_change_survives_a_split() -> None:
    """A split restates units, not people, so the headcount is still readable."""
    series = _series([100.0, 0.01], units=[1000.0, 10_000_000.0], investors=[100, 250])
    splits = {s.tarih for s in analytics.detect_splits(series)}
    assert analytics.net_flow(series, splits=splits).yatirimci_degisim == 150


def test_flow_share_is_measured_against_the_opening_size() -> None:
    """A billion into a 200-billion fund is noise; into a 2-billion fund it is
    the story. The percentage is what makes those comparable."""
    series = _series([10.0, 10.0], units=[1000.0, 1100.0])
    assert analytics.net_flow(series, splits=set()).yuzde == pytest.approx(10.0)


# --- Sharpe and the risk-free rate -----------------------------------------


def test_sharpe_is_refused_without_a_deposit_rate() -> None:
    """Turkish deposits paid ~40%. A zero risk-free rate would not make the
    ratio slightly generous, it would make a money-market fund look
    exceptional — the opposite of what the ratio is for."""
    series = _series(_wobbly(1.60))
    assert analytics.sharpe(series, risk_free_pct=None) is None
    assert analytics.sortino(series, risk_free_pct=None) is None
    assert analytics.sharpe(series, risk_free_pct=40.0) is not None


def test_a_fund_matching_the_deposit_rate_scores_near_zero() -> None:
    """A money-market fund tracking the deposit rate has earned no excess.

    Its series still wobbles — the lowest annualised volatility across 595 funds
    with a full year of history is 1.12% — so the ratio is defined, and it
    should land at roughly nothing.
    """
    series = _series(_wobbly(1.40, sessions=260))
    score = analytics.sharpe(series, risk_free_pct=40.0)
    assert score is not None
    assert abs(score) < 1.5


def test_a_flat_series_yields_no_sharpe_but_a_real_sortino() -> None:
    """The two ratios diverge here, and correctly.

    A suspended fund republishing one price has no volatility at all, so
    Sharpe's denominator is genuinely zero and any excess divided by it reads as
    brilliance. Sortino measures deviation below a positive target instead, and
    a flat fund misses a 40% deposit rate every single session — so its
    denominator is real and the very negative answer is a true statement about
    the fund rather than an artefact.
    """
    series = _series([100.0] * 300)
    assert analytics.annualised_volatility(analytics.daily_returns(series)) == pytest.approx(0.0)
    assert analytics.sharpe(series, risk_free_pct=40.0) is None
    downside = analytics.sortino(series, risk_free_pct=40.0)
    assert downside is not None and downside < -10.0


# --- Windows that are too short --------------------------------------------


def test_a_200_day_average_is_refused_over_30_days() -> None:
    """Not a slower average — a different statistic under the same name."""
    series = _series([100.0] * 30)
    assert analytics.moving_average(series, 200) is None
    assert analytics.moving_average(series, 20) == pytest.approx(100.0)


def test_trend_is_unlabelled_without_both_averages() -> None:
    assert analytics.trend_label(100.0, 95.0, None) is None
    assert analytics.trend_label(100.0, 95.0, 90.0) == "yukari"
    assert analytics.trend_label(90.0, 95.0, 100.0) == "asagi"
    assert analytics.trend_label(100.0, 95.0, 110.0) == "karisik"


def test_volatility_needs_a_minimum_of_observations() -> None:
    assert analytics.annualised_volatility([0.01, -0.01]) is None


# --- Drawdown and Calmar ---------------------------------------------------


def test_max_drawdown_measures_peak_to_trough() -> None:
    series = _series([100.0, 120.0, 60.0, 90.0])
    assert analytics.max_drawdown(series) == pytest.approx(-50.0)


def test_calmar_is_refused_when_nothing_ever_fell() -> None:
    series = _series([100.0 * (1.001**i) for i in range(300)])
    assert analytics.max_drawdown(series) == pytest.approx(0.0)
    assert analytics.calmar(series) is None


# --- Monthly returns and consistency ---------------------------------------


def test_monthly_returns_chain_close_to_close() -> None:
    series = [
        Session(date(2026, 1, 15), 100.0, None, None, None),
        Session(date(2026, 1, 31), 110.0, None, None, None),
        Session(date(2026, 2, 27), 121.0, None, None, None),
    ]
    months = analytics.monthly_returns(series)
    assert months[date(2026, 2, 1)] == pytest.approx(0.10)
    assert date(2026, 1, 1) not in months


def test_a_gap_month_is_skipped_rather_than_chained() -> None:
    """Chaining across a missing month would label a two-month return as one,
    and the consistency figure is a count of months."""
    series = [
        Session(date(2026, 1, 31), 100.0, None, None, None),
        Session(date(2026, 3, 31), 121.0, None, None, None),
    ]
    assert analytics.monthly_returns(series) == {}


def test_consistency_reports_its_denominator() -> None:
    """Nine of twenty-four and nine of eleven are different claims. A bare count
    reads as the first while a young fund only supports the second."""
    fund = {date(2026, m, 1): 0.05 for m in range(1, 6)}
    peers = {date(2026, m, 1): 0.01 for m in range(1, 4)}
    beaten, total = analytics.months_beating_peers(fund, peers, limit=24)
    assert (beaten, total) == (3, 3)


def test_consistency_is_empty_when_no_month_overlaps() -> None:
    fund = {date(2026, 1, 1): 0.05}
    assert analytics.months_beating_peers(fund, {date(2025, 1, 1): 0.01}, limit=24) == (0, 0)


# --- Trend against cash ----------------------------------------------------


def test_cash_deflation_turns_a_rising_chart_into_the_real_question() -> None:
    """A fund compounding at 20% in a country where cash pays 40% is losing.

    Its nominal chart rises the whole way, which is why the nominal trend label
    reads "yukari" for 827 of 960 funds and carries almost nothing.
    """
    nominal = _series(_wobbly(1.20, sessions=300))
    assert (
        analytics.trend_label(
            nominal[-1].fiyat,
            analytics.moving_average(nominal, 50),
            analytics.moving_average(nominal, 200),
        )
        == "yukari"
    )

    deflated = analytics.deflate_by_cash(nominal, annual_rate_pct=40.0)
    assert (
        analytics.trend_label(
            deflated[-1].fiyat,
            analytics.moving_average(deflated, 50),
            analytics.moving_average(deflated, 200),
        )
        == "asagi"
    )


def test_a_fund_beating_cash_still_trends_up_after_deflation() -> None:
    nominal = _series(_wobbly(1.80, sessions=300))
    deflated = analytics.deflate_by_cash(nominal, annual_rate_pct=40.0)
    assert (
        analytics.trend_label(
            deflated[-1].fiyat,
            analytics.moving_average(deflated, 50),
            analytics.moving_average(deflated, 200),
        )
        == "yukari"
    )


def test_deflation_preserves_the_flow_fields() -> None:
    """Only price is restated. Units and headcount are unaffected by a rate."""
    series = _series([10.0, 10.0], units=[1000.0, 1500.0], investors=[10, 20])
    deflated = analytics.deflate_by_cash(series, annual_rate_pct=40.0)
    assert [s.pay_adedi for s in deflated] == [1000.0, 1500.0]
    assert [s.yatirimci_sayisi for s in deflated] == [10, 20]
    assert deflated[0].fiyat == pytest.approx(10.0)
    assert deflated[1].fiyat is not None and deflated[1].fiyat < 10.0
