"""Bounded candle queries for the chart API.

Serves OHLCV pages from ``market_data.candles`` for the dashboard
candlestick charts. Two serving modes per interval:

* **native** — the interval is stored as-is (1m, 5m, 1h) and rows are
  returned directly. Only closed candles are ever persisted (the
  ingester skips the in-progress kline), so no tail filtering is needed
  beyond clamping ``to`` to now.
* **aggregate** — the interval is derived on the fly with TimescaleDB
  ``time_bucket`` from a finer stored interval (15m ← 1m, 4h ← 1h,
  1d ← 1h). Native 4h/1d rows exist but are stale one-shot backfills;
  aggregating from the live-ingested 1h keeps every interval current
  and avoids stitching two sources in one response. Only fully-elapsed,
  fully-covered buckets are emitted: ``to`` floors to the last complete
  bucket boundary and ``from`` ceils to the next one.

Pagination is cursor-based going backwards in time: each page returns
the most recent ``limit`` candles strictly before ``to`` (ascending
within the page) plus ``next_before`` to pass back as the next ``to``.
``has_more`` is a hint (page full == probably more); an empty page is
the authoritative end of history.

Performance: the hypertable has ~270 chunks and an unbounded
``open_time < now`` predicate makes the planner consider all of them
(~180ms planning). Every first-pass query therefore scans a bounded
window of ``limit × interval × WINDOW_SLACK``; if that window comes
back underfilled (gap in the data or start of history) a single
full-range fallback query runs. Both shapes execute in <10ms against
compressed and uncompressed chunks via the ``uq_candle`` index.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import text

DEFAULT_LIMIT = 600
MAX_LIMIT = 1500
#: First-pass scan window = limit × interval × WINDOW_SLACK. Wide enough
#: that small gaps don't trigger the fallback, narrow enough for chunk
#: exclusion to keep planning cheap.
WINDOW_SLACK = 3
#: Stand-in for "no lower bound" — predates every crypto market, so the
#: fallback query can keep a uniform parameterized shape.
HISTORY_FLOOR = datetime(2009, 1, 1, tzinfo=UTC)
#: PostgreSQL ``time_bucket`` origin (2000-01-03 UTC). Python-side bucket
#: boundary math must agree exactly with what time_bucket() produces.
_BUCKET_ORIGIN = datetime(2000, 1, 3, tzinfo=UTC)


class CandleQueryError(ValueError):
    """Invalid candle query parameters (maps to HTTP 422)."""


@dataclass(frozen=True)
class IntervalSpec:
    """How one chart interval is served."""

    name: str
    duration: timedelta
    #: None → stored natively; otherwise the stored interval to aggregate from.
    source_interval: str | None


SUPPORTED_INTERVALS: dict[str, IntervalSpec] = {
    "1m": IntervalSpec("1m", timedelta(minutes=1), None),
    "5m": IntervalSpec("5m", timedelta(minutes=5), None),
    "15m": IntervalSpec("15m", timedelta(minutes=15), "1m"),
    # 30m ← the live-ingested 5m (6 buckets): derived on the fly like 15m/4h/1d
    # so it stays current without a separate ingest or a stale native backfill.
    "30m": IntervalSpec("30m", timedelta(minutes=30), "5m"),
    "1h": IntervalSpec("1h", timedelta(hours=1), None),
    "4h": IntervalSpec("4h", timedelta(hours=4), "1h"),
    "1d": IntervalSpec("1d", timedelta(days=1), "1h"),
    # 1w ← the stored 1d. time_bucket's origin (2000-01-03) is a Monday, so the
    # buckets are trading weeks rather than arbitrary seven-day blocks. Only
    # meaningful where 1d is STORED — for crypto the daily series is itself
    # derived, so the dashboard offers this on the native-daily venues alone.
    "1w": IntervalSpec("1w", timedelta(days=7), "1d"),
}


def interval_spec_for(exchange: str, interval: str) -> IntervalSpec:
    """Serving spec for one supported interval (the same on every venue)."""
    del exchange
    return SUPPORTED_INTERVALS[interval]


@dataclass(frozen=True)
class CandleQuery:
    """Validated candle query parameters."""

    symbol: str
    exchange: str
    interval: str
    from_time: datetime | None
    to_time: datetime | None
    limit: int


@dataclass(frozen=True)
class ResolvedWindow:
    """Effective query bounds after clamping and bucket alignment."""

    #: User lower bound (aligned for aggregates); None = unbounded history.
    from_time: datetime | None
    #: Exclusive upper bound, clamped to now / last complete bucket.
    to_time: datetime
    #: First-pass scan lower bound (>= from_time when from_time is set).
    scan_from: datetime


@dataclass(frozen=True)
class CandleRow:
    """One OHLCV candle in transport form."""

    open_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float
    trade_count: int


@dataclass(frozen=True)
class CandlePage:
    """One page of candles, ascending by open_time."""

    candles: tuple[CandleRow, ...]
    has_more: bool
    next_before: datetime | None
    source: str  # "native" | "aggregate"
    source_interval: str | None
    fallback_used: bool


@dataclass(frozen=True)
class SeriesCoverage:
    """Coverage of one stored (exchange, symbol, interval) series."""

    exchange: str
    symbol: str
    interval: str
    first_open_time: datetime
    last_open_time: datetime
    candle_count: int


class AsyncExecutor(Protocol):
    """The slice of AsyncSession this module needs (test-stubbable)."""

    async def execute(self, statement: Any, params: Any = None, /) -> Any: ...  # noqa: E704


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def build_query(
    *,
    symbol: str,
    exchange: str,
    interval: str,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    limit: int = DEFAULT_LIMIT,
) -> CandleQuery:
    """Validate raw parameters into a :class:`CandleQuery`.

    Naive datetimes are treated as UTC.
    """
    symbol = symbol.strip()
    exchange = exchange.strip()
    if not symbol:
        raise CandleQueryError("symbol must not be blank")
    if not exchange:
        raise CandleQueryError("exchange must not be blank")
    if interval not in SUPPORTED_INTERVALS:
        supported = ", ".join(SUPPORTED_INTERVALS)
        raise CandleQueryError(f"unsupported interval {interval!r}; supported: {supported}")
    if not 1 <= limit <= MAX_LIMIT:
        raise CandleQueryError(f"limit must be between 1 and {MAX_LIMIT}")

    from_utc = _ensure_utc(from_time)
    to_utc = _ensure_utc(to_time)
    if from_utc is not None and to_utc is not None and from_utc >= to_utc:
        raise CandleQueryError("'from' must be strictly before 'to'")

    return CandleQuery(
        symbol=symbol,
        exchange=exchange,
        interval=interval,
        from_time=from_utc,
        to_time=to_utc,
        limit=limit,
    )


def floor_bucket(value: datetime, duration: timedelta) -> datetime:
    """Largest bucket boundary <= value (matches time_bucket())."""
    offset = (value - _BUCKET_ORIGIN) % duration
    return value - offset


def ceil_bucket(value: datetime, duration: timedelta) -> datetime:
    """Smallest bucket boundary >= value (matches time_bucket())."""
    floored = floor_bucket(value, duration)
    if floored == value:
        return value
    return floored + duration


def resolve_window(query: CandleQuery, *, now: datetime) -> ResolvedWindow | None:
    """Compute effective bounds; None means the result is empty by construction."""
    spec = interval_spec_for(query.exchange, query.interval)
    cutoff = min(query.to_time, now) if query.to_time is not None else now

    if spec.source_interval is None:
        to_time = cutoff
        from_time = query.from_time
    else:
        # Only fully-elapsed buckets: floor the upper bound to a boundary.
        to_time = floor_bucket(cutoff, spec.duration)
        # Only fully-covered buckets: ceil the lower bound to a boundary.
        from_time = ceil_bucket(query.from_time, spec.duration) if query.from_time is not None else None

    if to_time <= HISTORY_FLOOR:
        return None
    if from_time is not None and from_time >= to_time:
        return None

    scan_from = to_time - spec.duration * query.limit * WINDOW_SLACK
    if from_time is not None:
        scan_from = max(scan_from, from_time)

    return ResolvedWindow(from_time=from_time, to_time=to_time, scan_from=scan_from)


_NATIVE_SQL = """
SELECT open_time, open, high, low, close, volume, quote_volume, trade_count
FROM market_data.candles
WHERE exchange = :exchange
  AND symbol = :symbol
  AND interval = :interval
  AND open_time >= :from_time
  AND open_time < :to_time
ORDER BY open_time DESC
LIMIT :limit
"""

# first()/last() are TimescaleDB aggregates; buckets are emitted only for
# source rows inside the aligned [from, to) range, so head/tail buckets are
# always fully covered by the range (gaps inside the source data excepted).
_AGGREGATE_SQL = """
SELECT
    time_bucket(:bucket_width, open_time) AS bucket_start,
    first(open, open_time) AS open,
    max(high) AS high,
    min(low) AS low,
    last(close, open_time) AS close,
    sum(volume) AS volume,
    sum(quote_volume) AS quote_volume,
    sum(trade_count)::bigint AS trade_count
FROM market_data.candles
WHERE exchange = :exchange
  AND symbol = :symbol
  AND interval = :interval
  AND open_time >= :from_time
  AND open_time < :to_time
GROUP BY bucket_start
ORDER BY bucket_start DESC
LIMIT :limit
"""


def _to_candle_row(row: Any) -> CandleRow:
    return CandleRow(
        open_time=row[0],
        open=float(row[1]),
        high=float(row[2]),
        low=float(row[3]),
        close=float(row[4]),
        volume=float(row[5]),
        quote_volume=float(row[6]),
        trade_count=int(row[7]),
    )


async def _run(
    executor: AsyncExecutor,
    query: CandleQuery,
    spec: IntervalSpec,
    from_time: datetime,
    to_time: datetime,
) -> list[Any]:
    params: dict[str, Any] = {
        "exchange": query.exchange,
        "symbol": query.symbol,
        "interval": spec.source_interval or spec.name,
        "from_time": from_time,
        "to_time": to_time,
        "limit": query.limit,
    }
    if spec.source_interval is None:
        sql = _NATIVE_SQL
    else:
        sql = _AGGREGATE_SQL
        params["bucket_width"] = spec.duration
    result = await executor.execute(text(sql), params)
    rows: list[Any] = result.all()
    return rows


async def fetch_candles(
    executor: AsyncExecutor,
    query: CandleQuery,
    *,
    now: datetime,
) -> CandlePage:
    """Fetch one page of candles ending at (exclusive) the query's ``to``."""
    spec = interval_spec_for(query.exchange, query.interval)
    source = "native" if spec.source_interval is None else "aggregate"

    def _empty() -> CandlePage:
        return CandlePage(
            candles=(),
            has_more=False,
            next_before=None,
            source=source,
            source_interval=spec.source_interval,
            fallback_used=False,
        )

    window = resolve_window(query, now=now)
    if window is None:
        return _empty()

    rows = await _run(executor, query, spec, window.scan_from, window.to_time)

    fallback_used = False
    full_from = window.from_time if window.from_time is not None else HISTORY_FLOOR
    if len(rows) < query.limit and window.scan_from > full_from:
        # Underfilled window: gap in the data or start of history — rescan
        # the whole allowed range once.
        rows = await _run(executor, query, spec, full_from, window.to_time)
        fallback_used = True

    candles = tuple(_to_candle_row(row) for row in reversed(rows))
    return CandlePage(
        candles=candles,
        has_more=len(candles) == query.limit,
        next_before=candles[0].open_time if candles else None,
        source=source,
        source_interval=spec.source_interval,
        fallback_used=fallback_used,
    )


_META_SQL = """
SELECT exchange, symbol, interval, min(open_time), max(open_time), count(*)
FROM market_data.candles
GROUP BY exchange, symbol, interval
ORDER BY exchange, symbol, interval
"""


async def fetch_meta(executor: AsyncExecutor) -> list[SeriesCoverage]:
    """Per-series coverage of the stored candle data.

    Full-table group-by (~1.6s on the current 12M-row hypertable) — the
    route layer caches this with a TTL.
    """
    result = await executor.execute(text(_META_SQL))
    return [
        SeriesCoverage(
            exchange=row[0],
            symbol=row[1],
            interval=row[2],
            first_open_time=row[3],
            last_open_time=row[4],
            candle_count=int(row[5]),
        )
        for row in result.all()
    ]


_RECENT_SYMBOLS_SQL = """
SELECT symbol
FROM market_data.candles
WHERE exchange = :exchange
  AND interval = :interval
  AND open_time > :since
GROUP BY symbol
"""


async def fetch_recent_symbols(executor: AsyncExecutor, *, exchange: str, interval: str, since: datetime) -> list[str]:
    """Distinct symbols with a candle newer than ``since`` for (exchange, interval).

    Powers the live ingester's auto-adoption of recently-backfilled pairs. The
    ``open_time > since`` bound keeps hypertable chunk exclusion effective.
    """
    result = await executor.execute(
        text(_RECENT_SYMBOLS_SQL),
        {"exchange": exchange, "interval": interval, "since": since},
    )
    return [row[0] for row in result.all()]


_LATEST_OPEN_TIMES_SQL = """
SELECT symbol, MAX(open_time)
FROM market_data.candles
WHERE exchange = :exchange
  AND interval = :interval
GROUP BY symbol
"""


# ----------------------------------------------------------------------
# Series freshness
# ----------------------------------------------------------------------

#: Extra pipeline lag tolerated on top of the interval before a series is
#: called stale; REST polling needs only a small slack.
_FRESHNESS_ALLOWANCE = timedelta(minutes=2)


@dataclass(frozen=True)
class SeriesFreshness:
    """Session-aware freshness verdict for one stored series."""

    #: Data age vs the venue's last tradable instant (0.0 == fully fresh).
    staleness_seconds: float
    #: True/False verdict against the interval budget; None when the
    #: interval is unknown and no expectation can be stated.
    stale: bool | None


def evaluate_series_freshness(coverage: SeriesCoverage, *, now: datetime) -> SeriesFreshness:
    """Judge one series' freshness.

    The series end (``last_open_time + interval``) is compared against now.
    Budget = 2 x interval + a small pipeline allowance. An unknown interval
    (research backfill etc.) reports its raw age but gets no verdict.
    """
    spec = SUPPORTED_INTERVALS.get(coverage.interval)
    if spec is None:
        age = max(now - coverage.last_open_time, timedelta(0))
        return SeriesFreshness(staleness_seconds=age.total_seconds(), stale=None)

    series_end = coverage.last_open_time + spec.duration
    staleness = max(now - series_end, timedelta(0))
    budget = 2 * spec.duration + _FRESHNESS_ALLOWANCE
    return SeriesFreshness(
        staleness_seconds=staleness.total_seconds(),
        stale=staleness > budget,
    )
