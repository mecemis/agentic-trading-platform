"""Local candle coverage + gap analysis over market_data.candles.

Feeds the coverage badge and the backfill modal's missing-interval summary.
Two queries, both scoped to one (exchange, symbol, stored-interval):

* ``fetch_coverage`` — cheap min/max/count via the (symbol, interval, open_time)
  index; gives first/last/count for the leading/trailing gap math in
  ``planning.compute_gaps``.
* ``find_interior_gaps`` — a bounded LEAD-window scan that surfaces holes
  *inside* [first, last] (missed ingestion). Bounded to the requested range and
  capped, because on the multi-million-row hypertable an unbounded window scan
  is expensive.

Kept behind the ``AsyncExecutor`` protocol (same shape as ``candle_query``) so
the SQL result-shaping is unit-testable with a stub, no live DB.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import text

from market_data_svc.backfill.planning import Gap, LocalCoverage, stored_interval_seconds

#: Cap on interior gaps returned — a coverage badge doesn't need thousands.
MAX_INTERIOR_GAPS = 200


class AsyncExecutor(Protocol):
    """The slice of AsyncSession this module needs (test-stubbable)."""

    async def execute(self, statement: Any, params: Any = None, /) -> Any: ...


def _ensure_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


_COVERAGE_SQL = """
SELECT min(open_time) AS first_open, max(open_time) AS last_open, count(*) AS n
FROM market_data.candles
WHERE exchange = :exchange
  AND symbol = :symbol
  AND interval = :interval
"""


async def fetch_coverage(
    executor: AsyncExecutor,
    *,
    exchange: str,
    symbol: str,
    stored_interval: str,
) -> LocalCoverage:
    """Return first/last open_time + candle count for one stored series."""
    result = await executor.execute(
        text(_COVERAGE_SQL),
        {"exchange": exchange, "symbol": symbol, "interval": stored_interval},
    )
    row = result.first()
    if row is None or row[0] is None:
        return LocalCoverage(first_open_time=None, last_open_time=None, candle_count=0)
    return LocalCoverage(
        first_open_time=_ensure_utc(row[0]),
        last_open_time=_ensure_utc(row[1]),
        candle_count=int(row[2]),
    )


# Consecutive candles whose open_time delta exceeds one interval bracket a hole.
# gap_start = last present candle before the hole; gap_end = next present after.
# The missing range is (gap_start + interval, gap_end). We return that missing
# range as a Gap so it lines up with planning.Gap semantics (half-open, missing).
_INTERIOR_GAPS_SQL = """
WITH ordered AS (
    SELECT open_time,
           lead(open_time) OVER (ORDER BY open_time) AS next_open
    FROM market_data.candles
    WHERE exchange = :exchange
      AND symbol = :symbol
      AND interval = :interval
      AND open_time >= :start
      AND open_time < :end
)
SELECT open_time AS present_before, next_open AS present_after
FROM ordered
WHERE next_open IS NOT NULL
  AND EXTRACT(EPOCH FROM (next_open - open_time)) > :interval_seconds
ORDER BY open_time
LIMIT :limit
"""


async def find_interior_gaps(
    executor: AsyncExecutor,
    *,
    exchange: str,
    symbol: str,
    stored_interval: str,
    start: datetime,
    end: datetime,
) -> list[Gap]:
    """Holes strictly inside the stored data within [start, end)."""
    interval_s = stored_interval_seconds(stored_interval)
    result = await executor.execute(
        text(_INTERIOR_GAPS_SQL),
        {
            "exchange": exchange,
            "symbol": symbol,
            "interval": stored_interval,
            "start": _ensure_utc(start),
            "end": _ensure_utc(end),
            "interval_seconds": interval_s,
            "limit": MAX_INTERIOR_GAPS,
        },
    )
    gaps: list[Gap] = []
    for row in result.all():
        present_before = _ensure_utc(row[0])
        present_after = _ensure_utc(row[1])
        # Missing range excludes the present candles on either side.
        gap_start = datetime.fromtimestamp(present_before.timestamp() + interval_s, tz=UTC)
        gaps.append(Gap(start=gap_start, end=present_after))
    return gaps
