"""Finding the part of a price series that belongs to the company trading today.

A US ticker that is delisted can be reassigned years later, and the price store
keys history to the tape symbol rather than to the company — so MOBI's series
holds 305 sessions spread across a decade, which is two different companies
spliced end to end. Sixteen symbols in the store are like this.

Left alone, this is silent and one-directional: a value screen divides today's
earnings by a price path that includes a different company's collapse, and the
momentum term reads a decade-long "recovery" that never happened to anyone.

The detector is deliberately crude, because the signature is not subtle. A live
listing trades every session; a gap of months inside a series is not a quiet
period, it is a delisting. Anything shorter is left alone — trading halts,
holidays and thin small caps produce gaps of days, and cutting a series on those
would throw away real history.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

#: Calendar days without a session that mark a break rather than a quiet spell.
#: A long holiday plus a suspension is a few weeks; a delisting is months. 120
#: days sits well clear of both and matched every one of the sixteen known
#: recycled tickers when it was measured.
BREAK_GAP_DAYS = 120


@dataclass(frozen=True)
class SeriesIntegrity:
    """Where a symbol's usable history starts, and what was cut off."""

    series_from: date
    usable_from: date
    max_gap_days: int
    break_count: int

    @property
    def is_recycled(self) -> bool:
        return self.break_count > 0


def assess(sessions: list[date]) -> SeriesIntegrity | None:
    """Split a session list at its long gaps and keep the most recent segment.

    ``None`` for an empty series — a symbol with no price has no integrity
    question, and returning a row of zeroes would let a caller treat it as
    checked and clean.
    """
    if not sessions:
        return None
    ordered = sorted(sessions)
    usable_from = ordered[0]
    max_gap = 0
    breaks = 0
    for previous, current in zip(ordered, ordered[1:], strict=False):
        gap = (current - previous).days
        max_gap = max(max_gap, gap)
        if gap >= BREAK_GAP_DAYS:
            breaks += 1
            # Every break moves the usable start forward: only the segment after
            # the LAST one belongs to the company trading under this ticker now.
            usable_from = current
    return SeriesIntegrity(
        series_from=ordered[0],
        usable_from=usable_from,
        max_gap_days=max_gap,
        break_count=breaks,
    )
