"""Pure planning logic for operator candle backfill — no I/O.

Everything here is a pure function so the mode/range/interval/gap math is unit
-testable without a DB or Binance. The worker (``backfill/worker.py``) and the
command API (``ops_routes.py``) call into these to resolve a request into a
concrete job plan before any row is written.

Interval mapping (mirrors ``candle_query.SUPPORTED_INTERVALS``): the dashboard's
15m/4h/1d chart intervals are *aggregated on the fly* from stored 1m/1h candles,
so a backfill of those intervals actually writes the underlying **native** stored
interval. 1m/5m/1h are stored natively and backfilled as-is.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from platform_models import EQUITY_EXCHANGES, get_calendar

#: Requested chart interval → the NATIVE stored interval a backfill writes.
#: Crypto: 1d/4h are aggregated on the fly from stored 1h, so a backfill of
#: those writes 1h. 1m/5m/1h are stored natively.
STORED_INTERVAL: dict[str, str] = {
    "1m": "1m",
    "5m": "5m",
    "15m": "1m",
    "1h": "1h",
    "4h": "1h",
    "1d": "1h",
}

#: Equity venues store 1d NATIVELY (session-close daily bars) — bucketing
#: RTH-only 1h into UTC days would smear sessions (the E3.6/E2.3 trap). They
#: ingest 1h + 1d only; a backfill writes those natively.
EQUITY_STORED_INTERVAL: dict[str, str] = {
    "1h": "1h",
    "1d": "1d",
}

#: Whole-seconds duration of each *stored* interval. Backfill only ever writes
#: native stored intervals (crypto 1m/5m/1h; equity adds native 1d).
STORED_INTERVAL_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "1h": 3600,
    "1d": 86_400,
}

#: Approx RTH hourly bars per NYSE session (09:30–16:00 → ~7 hour-aligned bars).
_EQUITY_HOURLY_BARS_PER_SESSION = 7

SUPPORTED_REQUEST_INTERVALS: frozenset[str] = frozenset(STORED_INTERVAL)

VALID_MODES: frozenset[str] = frozenset({"requested_range", "missing_only", "custom", "max_history"})


class BackfillPlanError(ValueError):
    """Invalid backfill request (maps to HTTP 422)."""


def resolve_stored_interval(requested_interval: str, *, exchange: str = "binance") -> str:
    """Return the native stored interval a backfill of ``requested_interval`` writes.

    Equity venues serve 1d natively and ingest 1h + 1d only; crypto aggregates
    1d/4h from 1h. Raises :class:`BackfillPlanError` for an unsupported interval.
    """
    interval = requested_interval.strip()
    table = EQUITY_STORED_INTERVAL if exchange in EQUITY_EXCHANGES else STORED_INTERVAL
    stored = table.get(interval)
    if stored is None:
        supported = ", ".join(sorted(table))
        raise BackfillPlanError(f"unsupported interval {requested_interval!r} for {exchange}; supported: {supported}")
    return stored


def stored_interval_seconds(stored_interval: str) -> int:
    seconds = STORED_INTERVAL_SECONDS.get(stored_interval)
    if seconds is None:  # pragma: no cover - guarded by resolve_stored_interval
        raise BackfillPlanError(f"non-native stored interval {stored_interval!r}")
    return seconds


def _ensure_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


@dataclass(frozen=True)
class LocalCoverage:
    """Existing local coverage of one (exchange, symbol, stored-interval) series."""

    first_open_time: datetime | None
    last_open_time: datetime | None
    candle_count: int

    @property
    def is_empty(self) -> bool:
        return self.first_open_time is None or self.last_open_time is None


@dataclass(frozen=True)
class Gap:
    """A half-open [start, end) sub-range with no local candles."""

    start: datetime
    end: datetime

    def expected_candles(self, stored_interval: str, *, exchange: str = "binance") -> int:
        return expected_candle_count(self.start, self.end, stored_interval, exchange=exchange)


@dataclass(frozen=True)
class ResolvedRange:
    """Effective [start, end) bounds a job will cover, plus its missing gaps."""

    start: datetime
    end: datetime
    gaps: tuple[Gap, ...]

    def expected_missing_candles(self, stored_interval: str) -> int:
        """Total candles across the missing gaps at ``stored_interval``."""
        return sum(g.expected_candles(stored_interval) for g in self.gaps)


def expected_candle_count(start: datetime, end: datetime, stored_interval: str, *, exchange: str = "binance") -> int:
    """Number of closed candles in the half-open [start, end) at ``stored_interval``.

    Crypto venues trade 24/7 (span ÷ interval). Equity venues are session-gapped
    — count NYSE trading sessions (via the E0 calendar), not calendar time, so
    the estimate isn't inflated by nights/weekends (the "8,760 candles/year" bug).
    """
    if end <= start:
        return 0
    if exchange in EQUITY_EXCHANGES:
        return _equity_expected_count(_ensure_utc(start), _ensure_utc(end), stored_interval, exchange)
    span_s = (_ensure_utc(end) - _ensure_utc(start)).total_seconds()
    return int(span_s // stored_interval_seconds(stored_interval))


def _equity_expected_count(start: datetime, end: datetime, stored_interval: str, exchange: str) -> int:
    """Trading-session-aware candle count for an equity venue over [start, end)."""
    calendar = get_calendar(exchange)
    sessions = 0
    day = start.date()
    end_day = end.date()
    while day < end_day:
        if calendar.is_trading_day(day):
            sessions += 1
        day += timedelta(days=1)
    if stored_interval == "1h":
        return sessions * _EQUITY_HOURLY_BARS_PER_SESSION
    return sessions  # 1d (and any other native equity interval) = one per session


def compute_gaps(
    *,
    start: datetime,
    end: datetime,
    coverage: LocalCoverage,
    stored_interval: str,
) -> tuple[Gap, ...]:
    """Sub-ranges of [start, end) not covered by local data.

    Uses coverage first/last for leading/trailing gaps. Interior holes inside
    [first, last] are surfaced separately by the coverage layer (needs a
    per-bucket count query); this function is the pure boundary math and is
    safe to over-fetch — the insert path is idempotent (ON CONFLICT DO NOTHING),
    so re-fetching a covered bucket only skips.
    """
    start = _ensure_utc(start)
    end = _ensure_utc(end)
    if end <= start:
        return ()
    if coverage.is_empty:
        return (Gap(start, end),)

    assert coverage.first_open_time is not None and coverage.last_open_time is not None
    cov_first = _ensure_utc(coverage.first_open_time)
    cov_last = _ensure_utc(coverage.last_open_time)

    gaps: list[Gap] = []
    # Leading gap: requested history older than what we have.
    if start < cov_first:
        gaps.append(Gap(start, min(cov_first, end)))
    # Trailing gap: requested history newer than what we have.
    if end > cov_last:
        gaps.append(Gap(max(cov_last, start), end))
    return tuple(gaps)


def resolve_range(
    *,
    mode: str,
    requested_start: datetime | None,
    requested_end: datetime | None,
    coverage: LocalCoverage,
    earliest_available: datetime | None,
    stored_interval: str,
    now: datetime,
) -> ResolvedRange:
    """Resolve a (mode, requested bounds) into a concrete [start, end) + gaps.

    * ``requested_range`` / ``custom`` — use the explicit bounds (custom just
      signals the operator typed them; both need both bounds).
    * ``missing_only`` — cover only what's missing from the requested/available
      window (leading + trailing gaps vs. local coverage).
    * ``max_history`` — from Binance's earliest listing to now.

    ``end`` is always clamped to ``now`` (never persist the still-open candle;
    the fetch layer additionally drops the open kline).
    """
    if mode not in VALID_MODES:
        raise BackfillPlanError(f"unknown mode {mode!r}; supported: {', '.join(sorted(VALID_MODES))}")

    now = _ensure_utc(now)

    if mode == "max_history":
        if earliest_available is None:
            raise BackfillPlanError("max_history requires the symbol's earliest Binance listing time")
        start = _ensure_utc(earliest_available)
        end = now
    else:
        if requested_start is None or requested_end is None:
            raise BackfillPlanError(f"{mode} requires both start and end")
        start = _ensure_utc(requested_start)
        end = min(_ensure_utc(requested_end), now)

    if end <= start:
        raise BackfillPlanError("resolved range is empty (start must be strictly before end)")

    gaps = compute_gaps(start=start, end=end, coverage=coverage, stored_interval=stored_interval)

    if mode == "missing_only":
        # Only fill the holes; if fully covered, there is nothing to do.
        return ResolvedRange(start=start, end=end, gaps=gaps)

    # requested_range / custom / max_history fetch the whole span (idempotent
    # inserts skip already-present buckets), but we still report the gaps for
    # the UI's missing-interval summary and expected-missing count.
    return ResolvedRange(start=start, end=end, gaps=gaps)


def total_expected_candles(
    resolved: ResolvedRange, stored_interval: str, *, missing_only: bool, exchange: str = "binance"
) -> int:
    """Expected candle count for a job: the gap total (missing_only) or full span."""
    if missing_only:
        return sum(g.expected_candles(stored_interval, exchange=exchange) for g in resolved.gaps)
    return expected_candle_count(resolved.start, resolved.end, stored_interval, exchange=exchange)


def derive_idempotency_key(
    *,
    exchange: str,
    symbol: str,
    stored_interval: str,
    mode: str,
    start: datetime,
    end: datetime,
    requested_by: str,
) -> str:
    """Stable key for deduping/resuming identical requests.

    Same (exchange, symbol, stored-interval, mode, resolved range, requester) →
    same key → the command API resumes/returns the existing job instead of
    creating a duplicate.
    """
    parts = "|".join(
        [
            exchange.strip().lower(),
            symbol.strip().upper(),
            stored_interval,
            mode,
            _ensure_utc(start).isoformat(),
            _ensure_utc(end).isoformat(),
            requested_by.strip().lower(),
        ]
    )
    return hashlib.sha256(parts.encode("utf-8")).hexdigest()[:32]


@dataclass(frozen=True)
class JobSizeEstimate:
    """Rough Binance-call + duration estimate for a job, with a size warning."""

    expected_candles: int
    binance_calls: int
    est_seconds: float
    is_large: bool


#: Binance klines per REST call.
_KLINES_PER_CALL = 1000
#: Polite pacing per call (matches scripts/backfill_candles default 0.25s).
_SECONDS_PER_CALL = 0.25
#: Above this expected-candle count the UI shows a large-request warning.
_LARGE_JOB_CANDLES = 200_000


def estimate_job_size(expected_candles: int) -> JobSizeEstimate:
    calls = max(1, (expected_candles + _KLINES_PER_CALL - 1) // _KLINES_PER_CALL) if expected_candles else 0
    return JobSizeEstimate(
        expected_candles=expected_candles,
        binance_calls=calls,
        est_seconds=round(calls * _SECONDS_PER_CALL, 1),
        is_large=expected_candles > _LARGE_JOB_CANDLES,
    )


def max_history_start(now: datetime, max_history_days: int) -> datetime:
    """Floor for ``max_history`` when the symbol's listing time is unknown."""
    return _ensure_utc(now) - timedelta(days=max_history_days)
