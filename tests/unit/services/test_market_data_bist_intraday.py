"""Hourly volume and wicks, derived from cumulative quote samples.

The hourly endpoint publishes a close and nothing else. The live quote carries
the day's cumulative volume and its running extremes, so between two samples an
hour apart the volume difference IS that hour's volume.

The asymmetry these tests pin down is the whole point: an hour that SET the
day's high has a knowable high; an hour that did not has one somewhere between
its own body and the day's, and nothing published narrows it. The second case
must stay unfilled — a number written into that gap is the one a reader would
take as measured.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest
from market_data_svc.bist import intraday
from market_data_svc.bist.client import ISTANBUL

pytestmark = pytest.mark.unit


def _sample(hour: int, minute: int, *, vol: float | None, high: float | None = None, low: float | None = None):
    return intraday.QuoteSample(
        taken=datetime(2026, 9, 3, hour, minute, tzinfo=ISTANBUL),
        cumulative_volume=vol,
        day_high=high,
        day_low=low,
    )


def test_an_hours_volume_is_the_difference_between_cumulative_readings() -> None:
    """ASELS read 81,748,010 at 10:19 and 10,235,885,813 at 18:09 on the same
    day — cumulative, so only the delta belongs to any one hour."""
    fills = intraday.fills_from([_sample(11, 5, vol=1_000.0), _sample(12, 5, vol=1_750.0)])
    assert len(fills) == 1
    assert fills[0].volume == 750.0
    assert fills[0].hour == datetime(2026, 9, 3, 11, 0, tzinfo=ISTANBUL)


def test_a_pair_spanning_more_than_an_hour_is_dropped() -> None:
    """Its volume covers several bars, and charging it to one would overstate
    that bar by everything the others traded."""
    assert intraday.fills_from([_sample(10, 5, vol=1_000.0), _sample(14, 5, vol=9_000.0)]) == []


def test_a_reading_that_went_backwards_is_not_a_volume() -> None:
    """The cumulative figure resets with the session; a negative delta means
    the samples straddle two different days."""
    fills = intraday.fills_from([_sample(17, 5, vol=9_000.0), _sample(18, 5, vol=120.0)])
    assert fills and fills[0].volume is None


def test_an_extreme_counts_only_for_the_hour_that_actually_set_it() -> None:
    """A rising day-high means the new high was made in that interval."""
    fills = intraday.fills_from(
        [_sample(11, 5, vol=1.0, high=100.0, low=90.0), _sample(12, 5, vol=2.0, high=104.0, low=90.0)]
    )
    assert fills[0].high == 104.0
    # The low did not move, so this hour's own low stays unknown.
    assert fills[0].low is None


def test_an_hour_that_set_no_extreme_gets_none_rather_than_a_guess() -> None:
    """Its high is somewhere between its body and the day's, and nothing
    published narrows it. A number there would be invention."""
    fills = intraday.fills_from(
        [_sample(11, 5, vol=1.0, high=100.0, low=90.0), _sample(12, 5, vol=2.0, high=100.0, low=90.0)]
    )
    assert fills[0].high is None
    assert fills[0].low is None


def test_a_fill_never_narrows_the_body_it_is_merged_into() -> None:
    """The body already traded, so an extreme contradicting it is the sample
    being wrong rather than the bar."""
    candle = {
        "open": Decimal("10"),
        "high": Decimal("12"),
        "low": Decimal("9"),
        "close": Decimal("12"),
        "volume": Decimal(0),
        "quote_volume": Decimal(0),
    }
    merged = intraday.apply_fill(
        candle, intraday.HourFill(hour=datetime(2026, 9, 3, 11, tzinfo=ISTANBUL), volume=500.0, high=11.0, low=9.5)
    )
    assert merged["high"] == 12.0
    assert merged["low"] == 9.0
    # The quote counts cumulative traded LIRA, never shares, so the delta is a
    # quote volume — the same column the daily bar puts lira in.
    assert merged["quote_volume"] == 500.0
    assert merged["volume"] == Decimal(0)


def test_a_fill_with_nothing_to_add_leaves_the_candle_alone() -> None:
    candle = {
        "open": Decimal("10"),
        "high": Decimal("11"),
        "low": Decimal("10"),
        "close": Decimal("11"),
        "volume": Decimal(0),
        "quote_volume": Decimal(0),
    }
    merged = intraday.apply_fill(
        candle, intraday.HourFill(hour=datetime(2026, 9, 3, 11, tzinfo=ISTANBUL), volume=None, high=None, low=None)
    )
    assert merged == candle


def test_a_sample_landing_far_from_the_hour_boundary_is_not_attributed() -> None:
    """The cycle runs hourly but not on the second. A few minutes late is the
    same hour; half an hour late is guesswork."""
    fills = intraday.fills_from([_sample(11, 5, vol=1.0), _sample(11, 50, vol=2.0)])
    assert fills == []
