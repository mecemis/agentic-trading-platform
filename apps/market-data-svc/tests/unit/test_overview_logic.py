"""Pure market-overview index computations."""

from __future__ import annotations

import pytest
from market_data_svc.overview.logic import (
    aggregate_funding,
    build_breadth,
    build_movers,
    funding_sentiment,
    pct_change,
    realized_vol_annualized_pct,
)


def test_pct_change() -> None:
    assert pct_change(100.0, 110.0) == pytest.approx(10.0)
    assert pct_change(100.0, 90.0) == pytest.approx(-10.0)
    assert pct_change(0.0, 50.0) == 0.0  # guards divide-by-zero


def test_breadth_counts_positive_returns() -> None:
    b = build_breadth({"A": 1.2, "B": -0.5, "C": 3.0, "D": 0.0})
    assert b == {"above": 2, "total": 4, "pct": 50.0}


def test_breadth_empty() -> None:
    assert build_breadth({}) == {"above": 0, "total": 0, "pct": 0.0}


def test_movers_ranks_gainers_and_losers() -> None:
    m = build_movers({"A": 5.0, "B": -3.0, "C": 1.0, "D": -8.0, "E": 2.0}, top_n=2)
    assert [g["symbol"] for g in m["gainers"]] == ["A", "E"]
    assert [x["symbol"] for x in m["losers"]] == ["D", "B"]


def test_movers_excludes_flat_and_wrong_side() -> None:
    m = build_movers({"A": 0.0, "B": -1.0}, top_n=3)
    assert m["gainers"] == []  # nothing strictly positive
    assert [x["symbol"] for x in m["losers"]] == ["B"]


def test_realized_vol_zero_for_flat_series() -> None:
    assert realized_vol_annualized_pct([100.0, 100.0, 100.0]) == 0.0


def test_realized_vol_positive_for_moving_series() -> None:
    vol = realized_vol_annualized_pct([100.0, 101.0, 100.0, 102.0, 99.0])
    assert vol > 0.0


def test_realized_vol_needs_two_returns() -> None:
    assert realized_vol_annualized_pct([100.0]) == 0.0


def test_aggregate_funding_reports_bps_annualised_and_sentiment() -> None:
    # BTC 6.3e-05/8h ≈ +6.9%/yr; a fat +0.0005/8h ≈ +54.75%/yr → very greedy mean.
    agg = aggregate_funding([("BTC-USDT", 6.3e-05), ("ALT-USDT", 5.0e-04)])
    assert agg["symbols"][0]["symbol"] == "ALT-USDT"  # sorted by annualised desc
    assert agg["mean_annualized_pct"] > 0.0
    assert agg["sentiment"] in {"greedy", "very_greedy"}


def test_funding_sentiment_thresholds() -> None:
    assert funding_sentiment(40.0) == "very_greedy"
    assert funding_sentiment(15.0) == "greedy"
    assert funding_sentiment(0.0) == "neutral"
    assert funding_sentiment(-5.0) == "cautious"
    assert funding_sentiment(-20.0) == "fearful"


@pytest.mark.unit
class TestEquityOverviewHelpers:
    """Equities roadmap E2.5: trend breadth + VIX gauge parsing."""
