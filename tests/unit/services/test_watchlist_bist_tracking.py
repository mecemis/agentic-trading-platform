"""A BIST row tracks the session, not the moment.

İş Yatırım publishes daily closes for the whole market and hourly ones only for
a recent window; there is no minute feed. Pinning a Turkish share to the crypto
default would query bars that do not exist, and the row would silently stop
updating — which is exactly how equities watched from the Squeeze Radar once
disappeared.
"""

from __future__ import annotations

import pytest
from market_data_svc.watchlist.logic import (
    BIST_FALLBACK_INTERVAL,
    BIST_TRACK_INTERVAL,
    track_interval_candidates,
    track_interval_for,
)

pytestmark = pytest.mark.unit


def test_bist_tracks_hourly_not_daily() -> None:
    """The daily series carries one point per session and only lands after
    18:20 Istanbul, because until the market settles the source's "close" is a
    live price. A row tracked on it read +0.00% for the whole trading day while
    the share was visibly moving, and woke up only after the market had shut."""
    assert track_interval_for("bist", "1m") == BIST_TRACK_INTERVAL == "1h"


def test_crypto_keeps_its_default() -> None:
    assert track_interval_for("binance", "1m") == "1m"


def test_us_equities_are_unchanged() -> None:
    """BIST was added beside the equity branch, not inside it."""
    assert track_interval_for("alpaca", "1m") == "1h"


def test_bist_falls_back_to_daily_never_to_minutes() -> None:
    """Hourly leads so the row moves during the session; daily stands behind it
    so a ticker with no hourly history is still watchable. Minutes do not exist
    in this market at all, so they must never appear in the ladder."""
    ladder = track_interval_candidates("bist", "1m")

    assert ladder == ("1h", "1d")
    assert ladder == (BIST_TRACK_INTERVAL, BIST_FALLBACK_INTERVAL)
    assert "1m" not in ladder
    assert "5m" not in ladder
