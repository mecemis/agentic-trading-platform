"""Unit tests for the watchlist's venue-aware tracking rules.

The watchlist is where "the scanner found something, keep an eye on it" lands,
so its failure mode is specific: a venue whose symbols have no bar at the pinned
interval becomes silently unwatchable. Adding answers "no price data", the row
never appears, and the operator sees an empty list rather than an error they can
act on. That happened twice — first for crypto mid-caps, then for equities.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from market_data_svc.watchlist.logic import (
    freshness_floor,
    interval_of_source,
    pct_change,
    track_interval_candidates,
)


@pytest.mark.unit
def test_the_crypto_ladder_is_untouched_by_the_equity_fallback() -> None:
    assert track_interval_candidates("binance", "1m") == ("1m", "5m", "1h")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [("candle_1d", "1d"), ("candle_1h", "1h"), ("candle_", "1m"), ("manual", "1m")],
)
def test_a_row_keeps_the_interval_it_was_created_with(source: str, expected: str) -> None:
    """Otherwise a daily-tracked row starts querying hourly data it does not
    have and quietly stops updating — worse than never being added."""
    assert interval_of_source(source, fallback="1m") == expected


@pytest.mark.unit
def test_a_24_7_venue_degrades_to_plain_wall_clock() -> None:
    now = datetime(2026, 8, 16, 12, 0, tzinfo=UTC)
    assert freshness_floor("binance", now, timedelta(hours=24)) == now - timedelta(hours=24)


@pytest.mark.unit
def test_pct_change_is_relative_to_the_entry_price() -> None:
    assert pct_change(110.0, 100.0) == pytest.approx(10.0)
    assert pct_change(90.0, 100.0) == pytest.approx(-10.0)
