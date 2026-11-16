"""The per-job candle-backfill loop — testable orchestration, no hard I/O deps.

``run_backfill_range`` walks a [start, end) window in Binance-page-sized chunks,
resuming from a cursor, and after each chunk persists progress and honours
cancellation + the per-job candle cap. All side effects (HTTP fetch, DB store,
progress save, cancel check, sleep, clock) are injected via :class:`RunnerDeps`
so the loop is unit-testable with fakes — no network, no DB.

Live-priority: the caller passes a shared ``rate_gate`` (an async semaphore) that
is held only around each Binance call and sized for backfill alone; the live
poller runs on its own path and is never gated by it. Combined with the
inter-call ``pace_s`` and 429/5xx backoff, backfill yields to live ingestion.
"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from market_data_svc.backfill.fetcher import (
    INTERVAL_MS,
    KLINES_LIMIT,
    ChunkOutcome,
    next_cursor_ms,
)
from market_data_svc.backfill.models import BackfillStatus

#: HTTP statuses worth retrying: 418 (IP ban warn), 429 (rate limit), 5xx, and
#: 451 (region block — retried a few times in case of a transient edge block).
_RETRYABLE_STATUS = frozenset({418, 429, 500, 502, 503, 504, 451})


@dataclass(frozen=True)
class ProgressUpdate:
    """A snapshot the loop hands to ``save_progress`` after each chunk."""

    cursor_open_time: datetime
    candles_fetched: int
    candles_inserted: int
    candles_skipped: int
    progress_pct: float


@dataclass(frozen=True)
class RunResult:
    """Terminal outcome of one backfill range run."""

    status: str  # BackfillStatus.{COMPLETED,PARTIAL,CANCELLED,FAILED}
    candles_fetched: int
    candles_inserted: int
    candles_skipped: int
    dropped_open: int
    cursor_open_time: datetime
    error: str | None = None


# Injected callables. Grouped so the loop signature stays readable.
FetchChunk = Callable[[str, str, int, int], Awaitable[list[list[Any]]]]
StoreChunk = Callable[[list[list[Any]], int], Awaitable[ChunkOutcome]]
SaveProgress = Callable[[ProgressUpdate], Awaitable[None]]
IsCancelled = Callable[[], Awaitable[bool]]
Sleep = Callable[[float], Awaitable[None]]
NowMs = Callable[[], int]


@dataclass
class RunnerDeps:
    """All side effects the backfill loop needs, injected for testability."""

    fetch_chunk: FetchChunk  # (symbol, interval, start_ms, end_ms) -> raw rows
    store_chunk: StoreChunk  # (rows, now_ms) -> ChunkOutcome (drop-open + idempotent insert)
    save_progress: SaveProgress
    is_cancelled: IsCancelled
    now_ms: NowMs
    sleep: Sleep
    rate_gate: Any  # async context manager (e.g. asyncio.Semaphore); None disables gating
    max_candles: int  # per-job cap on inserted candles (0 = unlimited)
    pace_s: float = 0.25
    max_retries: int = 5
    base_backoff_s: float = 1.0


def _to_ms(dt: datetime) -> int:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp() * 1000)


async def _fetch_with_backoff(
    deps: RunnerDeps,
    *,
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
) -> list[list[Any]]:
    """Fetch one chunk, retrying retryable HTTP errors with exponential backoff.

    Raises the last error if retries are exhausted or the error is non-retryable.
    """
    attempt = 0
    while True:
        try:
            gate = deps.rate_gate if deps.rate_gate is not None else contextlib.nullcontext()
            async with gate:
                return await deps.fetch_chunk(symbol, interval, start_ms, end_ms)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            attempt += 1
            if status not in _RETRYABLE_STATUS or attempt > deps.max_retries:
                raise
            await deps.sleep(deps.base_backoff_s * (2 ** (attempt - 1)))


async def run_backfill_range(
    deps: RunnerDeps,
    *,
    symbol: str,
    interval: str,
    ranges: Sequence[tuple[datetime, datetime]],
    resume_cursor: datetime | None,
) -> RunResult:
    """Backfill the given missing [start, end) sub-ranges (gaps), resumable.

    Fetches ONLY the supplied gap ranges — not the already-covered spans between
    them — so the Binance-call count matches the plan's gap-based estimate. The
    inserts are still idempotent, so overlapping/duplicate coverage is a no-op.

    ``resume_cursor`` skips ranges already fully covered and continues inside the
    range it falls in. Empty ``ranges`` (nothing missing) completes immediately.
    Terminal statuses: ``COMPLETED`` / ``CANCELLED`` / ``PARTIAL`` (per-job candle
    cap) / ``FAILED`` (non-retryable or retry-exhausted fetch).
    """
    interval_ms = INTERVAL_MS[interval]
    chunk_span_ms = interval_ms * KLINES_LIMIT
    norm = [(_to_ms(s), _to_ms(e)) for s, e in ranges]
    norm = [(s, e) for s, e in norm if e > s]
    total_span_ms = sum(e - s for s, e in norm)
    resume_ms = _to_ms(resume_cursor) if resume_cursor is not None else None

    fetched = inserted = skipped = dropped = 0
    covered_ms = 0
    last_pos_ms = resume_ms if resume_ms is not None else (norm[0][0] if norm else 0)

    def _pct() -> float:
        if total_span_ms <= 0:
            return 100.0
        return round(max(0.0, min(1.0, covered_ms / total_span_ms)) * 100.0, 2)

    def _result(status: str, error: str | None = None) -> RunResult:
        return RunResult(
            status=status,
            candles_fetched=fetched,
            candles_inserted=inserted,
            candles_skipped=skipped,
            dropped_open=dropped,
            cursor_open_time=datetime.fromtimestamp(last_pos_ms / 1000, tz=UTC),
            error=error,
        )

    for rstart_ms, rend_ms in norm:
        # Resume: a gap fully before the cursor is already covered.
        if resume_ms is not None and resume_ms >= rend_ms:
            covered_ms += rend_ms - rstart_ms
            continue
        pos_ms = rstart_ms
        if resume_ms is not None and resume_ms > rstart_ms:
            covered_ms += resume_ms - rstart_ms
            pos_ms = resume_ms
        last_pos_ms = pos_ms

        while pos_ms < rend_ms:
            if await deps.is_cancelled():
                return _result(BackfillStatus.CANCELLED)
            if deps.max_candles and inserted >= deps.max_candles:
                return _result(BackfillStatus.PARTIAL, error="per-job candle cap reached")

            chunk_end_ms = min(pos_ms + chunk_span_ms, rend_ms)
            try:
                rows = await _fetch_with_backoff(
                    deps, symbol=symbol, interval=interval, start_ms=pos_ms, end_ms=chunk_end_ms
                )
            except httpx.HTTPError as exc:
                return _result(BackfillStatus.FAILED, error=f"binance fetch failed: {exc!s}"[:500])

            outcome = await deps.store_chunk(rows, deps.now_ms())
            fetched += outcome.candles_written_attempt
            inserted += outcome.inserted
            skipped += outcome.candles_written_attempt - outcome.inserted
            dropped += outcome.dropped_open

            prev_pos = pos_ms
            if outcome.last_open_time_ms is None:
                # Empty window — advance past it (start-of-listing or a data gap).
                pos_ms = chunk_end_ms
            else:
                pos_ms = next_cursor_ms(outcome.last_open_time_ms, chunk_end_ms, interval)
            pos_ms = min(pos_ms, rend_ms)  # clamp to the gap end so progress can't overshoot
            covered_ms += pos_ms - prev_pos
            last_pos_ms = pos_ms

            await deps.save_progress(
                ProgressUpdate(
                    cursor_open_time=datetime.fromtimestamp(pos_ms / 1000, tz=UTC),
                    candles_fetched=fetched,
                    candles_inserted=inserted,
                    candles_skipped=skipped,
                    progress_pct=_pct(),
                )
            )
            await deps.sleep(deps.pace_s)

    return _result(BackfillStatus.COMPLETED)
