"""Turning cumulative quote samples into an hour's volume and, sometimes, a wick.

The hourly endpoint gives a close and nothing else. The live quote gives the
day's cumulative volume and the day's running extremes. Between two samples an
hour apart, the difference in cumulative volume IS that hour's volume — and if
the day's high rose between them, the new high was set in that interval and
belongs to that hour.

The asymmetry matters and is the reason this module refuses to do more. An hour
that set the day's high has a knowable high. An hour that did not has a high
somewhere between its own body and the day's, and nothing published narrows it
further. Writing a number into that gap would invent the one figure a reader
would treat as measured, so those hours keep the body they already had.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from market_data_svc.bist.client import ISTANBUL


@dataclass(frozen=True)
class QuoteSample:
    """One reading of the live quote."""

    taken: datetime
    cumulative_volume: float | None
    day_high: float | None
    day_low: float | None


@dataclass(frozen=True)
class HourFill:
    """What a pair of samples says about one hour."""

    hour: datetime
    volume: float | None
    high: float | None
    low: float | None


#: How far a sample may sit from an hour boundary and still be attributed to
#: that hour. The cycle runs hourly but not on the second, so a sample lands a
#: few minutes into the hour; beyond half an hour the pairing is guesswork and
#: the interval is skipped rather than misattributed.
_ATTRIBUTION_SLACK = timedelta(minutes=30)


def _hour_of(moment: datetime) -> datetime:
    return moment.astimezone(ISTANBUL).replace(minute=0, second=0, microsecond=0)


def fills_from(samples: list[QuoteSample]) -> list[HourFill]:
    """Derive each hour's volume, and its extreme where one was actually set.

    Consecutive samples are paired. A pair spanning more than one hour is
    dropped: its volume covers several bars and attributing it to one would
    overstate that bar by everything the others traded.
    """
    ordered = sorted(samples, key=lambda s: s.taken)
    out: list[HourFill] = []
    for earlier, later in zip(ordered, ordered[1:], strict=False):
        gap = later.taken - earlier.taken
        if gap <= timedelta(0) or gap > timedelta(hours=1) + _ATTRIBUTION_SLACK:
            continue
        # The hour the later sample closes out — the bar that has just ended.
        hour = _hour_of(later.taken) - timedelta(hours=1)
        if abs(later.taken - (hour + timedelta(hours=1))) > _ATTRIBUTION_SLACK:
            continue

        volume: float | None = None
        if earlier.cumulative_volume is not None and later.cumulative_volume is not None:
            delta = later.cumulative_volume - earlier.cumulative_volume
            # A negative delta means the day rolled over between samples, so
            # the later figure counts a different session; not this hour's.
            volume = delta if delta >= 0 else None

        # An extreme only belongs to this hour if it MOVED within it.
        high = (
            later.day_high
            if earlier.day_high is not None and later.day_high is not None and later.day_high > earlier.day_high
            else None
        )
        low = (
            later.day_low
            if earlier.day_low is not None and later.day_low is not None and 0 < later.day_low < earlier.day_low
            else None
        )
        out.append(HourFill(hour=hour, volume=volume, high=high, low=low))
    return out


def apply_fill(candle: dict[str, Any], fill: HourFill) -> dict[str, Any]:
    """Merge a derived fill into an hourly candle, never narrowing it.

    The high can only move up and the low only down: the body is already known
    to have traded, so an extreme that contradicts it would be the sample being
    wrong rather than the bar.
    """
    merged = dict(candle)
    if fill.volume is not None:
        # The quote publishes cumulative traded VALUE in lira, not a share
        # count, so the delta between two samples is a quote volume. It goes in
        # the same column the daily bar puts lira in — one column per meaning,
        # or the same field means shares at one interval and money at another.
        merged["quote_volume"] = fill.volume
    if fill.high is not None:
        merged["high"] = max(float(candle["high"]), fill.high)
    if fill.low is not None:
        merged["low"] = min(float(candle["low"]), fill.low)
    return merged
