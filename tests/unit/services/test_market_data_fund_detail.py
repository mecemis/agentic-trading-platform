"""F3 — assembling one fund's detail.

The three lines on the chart have to describe the same days, and most of what
can go wrong here is an alignment mistake that still produces a plausible
picture: a peer median zipped by position instead of by date slides a day out
and stays wrong for the rest of the window; a cash line defaulted to a flat 100
claims cash earned nothing in a country where it paid 40%.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from market_data_svc.tefas_funds import detail

pytestmark = pytest.mark.unit


def _row(day: date, price: float | None, units: float | None = 1000.0, investors: int | None = 100) -> dict[str, Any]:
    return {
        "tarih": day,
        "fiyat": price,
        "pay_adedi": units,
        "portfoy_buyukluk": (price * units) if price and units else None,
        "yatirimci_sayisi": investors,
    }


# --- Indexing ---------------------------------------------------------------


def test_the_series_is_rebased_to_100_at_its_first_close() -> None:
    rows = [_row(date(2026, 1, 1), 50.0), _row(date(2026, 1, 2), 55.0)]
    out = detail.index_series(rows)
    assert out[0]["endeks"] == pytest.approx(100.0)
    assert out[1]["endeks"] == pytest.approx(110.0)


def test_leading_sessions_without_a_price_do_not_become_the_base() -> None:
    """A null open would otherwise set the base and put the whole line at 100."""
    rows = [_row(date(2026, 1, 1), None), _row(date(2026, 1, 2), 50.0), _row(date(2026, 1, 3), 60.0)]
    out = detail.index_series(rows)
    assert out[0]["endeks"] is None
    assert out[1]["endeks"] == pytest.approx(100.0)
    assert out[2]["endeks"] == pytest.approx(120.0)


# --- The cash line ----------------------------------------------------------


def test_cash_compounds_from_100_at_the_deposit_rate() -> None:
    path = detail.cash_path(detail_sessions := 253, annual_rate_pct=40.0)
    assert path is not None
    assert path[0] == pytest.approx(100.0)
    # 252 sessions is a year, so the last of 253 points is one year on.
    assert path[detail_sessions - 1] == pytest.approx(140.0, rel=1e-3)


def test_no_deposit_rate_means_no_cash_line_rather_than_a_flat_one() -> None:
    """A flat 100 would say cash earned nothing, which is the most wrong thing
    this chart could claim in this market."""
    assert detail.cash_path(200, annual_rate_pct=None) is None


# --- Monthly flows ----------------------------------------------------------


def test_monthly_flow_counts_units_bought_at_that_session_price() -> None:
    rows = [
        _row(date(2026, 1, 30), 10.0, units=1000.0),
        _row(date(2026, 2, 10), 10.0, units=1500.0),
        _row(date(2026, 2, 27), 10.0, units=1500.0),
    ]
    flows = detail.monthly_flows(rows, split_days=set())
    february = next(f for f in flows if f["ay"] == date(2026, 2, 1))
    # The January close opens February's bucket, so the 500 units bought on the
    # 10th are counted in February rather than lost between months.
    assert february["net_akis"] == pytest.approx(5000.0)


def test_a_month_containing_a_split_reports_no_flow_rather_than_zero() -> None:
    rows = [
        _row(date(2026, 1, 30), 100.0, units=1000.0),
        _row(date(2026, 2, 2), 0.01, units=10_000_000.0),
        _row(date(2026, 2, 20), 0.01, units=10_000_000.0),
    ]
    flows = detail.monthly_flows(rows, split_days={date(2026, 2, 2)})
    february = next(f for f in flows if f["ay"] == date(2026, 2, 1))
    assert february["net_akis"] is None
    assert february["bolunme_var"] is True


def test_investor_change_survives_a_split_month() -> None:
    rows = [
        _row(date(2026, 1, 30), 100.0, units=1000.0, investors=100),
        _row(date(2026, 2, 2), 0.01, units=10_000_000.0, investors=250),
    ]
    flows = detail.monthly_flows(rows, split_days={date(2026, 2, 2)})
    february = next(f for f in flows if f["ay"] == date(2026, 2, 1))
    assert february["yatirimci_degisim"] == 150


# --- Windows ----------------------------------------------------------------


def test_an_unknown_window_falls_back_rather_than_erroring() -> None:
    assert detail.WINDOWS.get("nonsense", detail.WINDOWS[detail.DEFAULT_WINDOW]) == detail.WINDOWS["1y"]
    assert set(detail.WINDOWS) == {"1y", "3y", "5y"}
