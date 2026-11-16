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
from zoneinfo import ZoneInfo

from sqlalchemy import text

from platform_models import (
    EQUITY_EXCHANGES,
    NATIVE_DAILY_EXCHANGES,
    MarketCalendar,
    TradingSession,
    get_calendar,
    session_aware_staleness,
)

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

#: Some venues store `1d` natively (equity session-close bars from the
#: poller/EOD finalizer (E1), and Borsa Istanbul, whose source publishes daily
#: closes and nothing finer). The crypto `1d` spec aggregates from 1h,
#: which would smear RTH-only hourly bars into UTC-day buckets and
#: diverge from the official daily bar — never serve equities that way
#: (E2.3). Other aggregates (15m/30m/4h) stay as-is: their source
#: intervals simply aren't ingested for equities, so they return empty
#: pages rather than wrong data; the dashboard offers 1h/1d only.
_NATIVE_DAILY_OVERRIDES: dict[str, IntervalSpec] = {
    "1d": IntervalSpec("1d", timedelta(days=1), None),
}


def interval_spec_for(exchange: str, interval: str) -> IntervalSpec:
    """Venue-aware serving spec for one supported interval."""
    if exchange in NATIVE_DAILY_EXCHANGES:
        override = _NATIVE_DAILY_OVERRIDES.get(interval)
        if override is not None:
            return override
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


async def fetch_latest_open_times(executor: AsyncExecutor, *, exchange: str, interval: str) -> dict[str, datetime]:
    """Freshest stored ``open_time`` per symbol for (exchange, interval).

    Cursor hydration for pollers that resume from the candle store after a
    restart (Alpaca equity bars). The per-symbol MAX walks the ``uq_candle``
    index backwards, so no bounded time window is needed.
    """
    result = await executor.execute(
        text(_LATEST_OPEN_TIMES_SQL),
        {"exchange": exchange, "interval": interval},
    )
    return {row[0]: row[1] for row in result.all()}


# ----------------------------------------------------------------------
# Session-aware series freshness (equities roadmap E1.6)
# ----------------------------------------------------------------------

#: Extra pipeline lag tolerated on top of the interval before a series is
#: called stale. Alpaca free-SIP data is delayed-by-design (16-min window
#: edge + poll cadence); crypto REST polling needs only a small slack.
_FRESHNESS_ALLOWANCE_DEFAULT = timedelta(minutes=2)
_FRESHNESS_ALLOWANCE_BY_EXCHANGE: dict[str, timedelta] = {
    "alpaca": timedelta(minutes=20),
}

#: A daily equity bar becomes expected once the session has been closed
#: long enough for the SIP delay + EOD finalization to have run.
_DAILY_FINALIZE_GRACE = timedelta(minutes=40)

#: Sessions to walk back when locating the most recent finalized trading
#: day (covers long weekend + holiday clusters).
_FRESHNESS_LOOKBACK_DAYS = 10

_NY_TZ = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class SeriesFreshness:
    """Session-aware freshness verdict for one stored series."""

    #: Data age vs the venue's last tradable instant (0.0 == fully fresh).
    staleness_seconds: float
    #: True/False verdict against the interval budget; None when the
    #: interval is unknown and no expectation can be stated.
    stale: bool | None


def evaluate_series_freshness(coverage: SeriesCoverage, *, now: datetime) -> SeriesFreshness:
    """Judge one series' freshness without penalizing market closure.

    Intraday series: the series end (``last_open_time + interval``) is
    compared against ``previous_session_close(now)`` — a 24/7 venue is
    judged against *now*, an equity venue stops accruing staleness the
    moment its session closes (weekends/holidays are free). Budget =
    2 × interval + a per-venue pipeline allowance.

    Daily equity series: one bar per completed session is the contract,
    so the verdict is "is the bar for the most recent *finalized* session
    present?" — wall-clock budgets would false-alarm every Monday
    (weekend gap) or miss a dead pipeline for days.
    """
    spec = SUPPORTED_INTERVALS.get(coverage.interval)
    calendar = get_calendar(coverage.exchange)

    if coverage.exchange in EQUITY_EXCHANGES and coverage.interval == "1d":
        return _daily_equity_freshness(coverage, calendar, now)

    if spec is None:
        # Unknown interval (research backfill etc.) — report raw
        # session-aware age but refuse a verdict.
        age = session_aware_staleness(coverage.exchange, coverage.last_open_time, now)
        return SeriesFreshness(staleness_seconds=age.total_seconds(), stale=None)

    series_end = coverage.last_open_time + spec.duration
    reference = calendar.previous_session_close(now)
    staleness = max(reference - series_end, timedelta(0))
    allowance = _FRESHNESS_ALLOWANCE_BY_EXCHANGE.get(coverage.exchange, _FRESHNESS_ALLOWANCE_DEFAULT)
    budget = 2 * spec.duration + allowance
    return SeriesFreshness(
        staleness_seconds=staleness.total_seconds(),
        stale=staleness > budget,
    )


def _daily_equity_freshness(coverage: SeriesCoverage, calendar: MarketCalendar, now: datetime) -> SeriesFreshness:
    """Daily bars are judged per completed session, not per wall-clock day."""
    expected = _latest_finalized_session(calendar, now)
    if expected is None:
        # No finalized session within the lookback (impossible on a real
        # calendar) — no expectation, no verdict.
        return SeriesFreshness(staleness_seconds=0.0, stale=None)

    last_bar_date = coverage.last_open_time.astimezone(_NY_TZ).date()
    if last_bar_date >= expected.trading_date:
        return SeriesFreshness(staleness_seconds=0.0, stale=False)

    last_session = calendar.session_on(last_bar_date)
    last_close = last_session.close_at if last_session is not None else coverage.last_open_time
    staleness = max(expected.close_at - last_close, timedelta(0))
    return SeriesFreshness(staleness_seconds=staleness.total_seconds(), stale=True)


def _latest_finalized_session(calendar: MarketCalendar, now: datetime) -> TradingSession | None:
    """Most recent session whose close + finalize grace has elapsed."""
    local_date = now.astimezone(_NY_TZ).date()
    for days_back in range(_FRESHNESS_LOOKBACK_DAYS + 1):
        session = calendar.session_on(local_date - timedelta(days=days_back))
        if session is not None and session.close_at + _DAILY_FINALIZE_GRACE <= now:
            return session
    return None
