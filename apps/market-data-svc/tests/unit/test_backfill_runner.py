"""Unit tests for the per-job backfill loop (fakes, no network/DB)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from market_data_svc.backfill.fetcher import INTERVAL_MS, ChunkOutcome
from market_data_svc.backfill.models import BackfillStatus
from market_data_svc.backfill.runner import (
    ProgressUpdate,
    RunnerDeps,
    run_backfill_range,
)

_START = datetime(2026, 1, 1, tzinfo=UTC)


def _http_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://fapi.binance.com/fapi/v1/klines")
    response = httpx.Response(status, text="err", request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


class _FakeBackfill:
    """Injectable side effects for the loop; deterministic cursor advance."""

    def __init__(
        self,
        *,
        interval: str = "1h",
        inserted_per_chunk: int = 5,
        cancel_after: int | None = None,
        fail_status: int | None = None,
        fail_times: int = 0,
    ) -> None:
        self.interval = interval
        self.inserted_per_chunk = inserted_per_chunk
        self.cancel_after = cancel_after
        self.fail_status = fail_status
        self.fail_times = fail_times
        self.progress: list[ProgressUpdate] = []
        self.sleeps: list[float] = []
        self.fetch_calls = 0

    async def fetch_chunk(self, symbol: str, interval: str, start_ms: int, end_ms: int) -> list[list[Any]]:
        self.fetch_calls += 1
        if self.fail_times > 0 and self.fail_status is not None:
            self.fail_times -= 1
            raise _http_error(self.fail_status)
        # One kline at the last bar of the window → cursor jumps to end of chunk.
        last_open = end_ms - INTERVAL_MS[interval]
        return [[last_open, "1", "1", "1", "1", "1", end_ms - 1, "1", 1]]

    async def store_chunk(self, rows: list[list[Any]], now_ms: int) -> ChunkOutcome:
        if not rows:
            return ChunkOutcome(0, 0, 0, 0, None)
        last_open = int(rows[-1][0])
        return ChunkOutcome(
            rows_seen=1,
            candles_written_attempt=self.inserted_per_chunk,
            inserted=self.inserted_per_chunk,
            dropped_open=0,
            last_open_time_ms=last_open,
        )

    async def save_progress(self, upd: ProgressUpdate) -> None:
        self.progress.append(upd)

    async def is_cancelled(self) -> bool:
        return self.cancel_after is not None and len(self.progress) >= self.cancel_after

    def now_ms(self) -> int:
        return 4_000_000_000_000

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def deps(self, *, max_candles: int = 0) -> RunnerDeps:
        return RunnerDeps(
            fetch_chunk=self.fetch_chunk,
            store_chunk=self.store_chunk,
            save_progress=self.save_progress,
            is_cancelled=self.is_cancelled,
            now_ms=self.now_ms,
            sleep=self.sleep,
            rate_gate=None,
            max_candles=max_candles,
            pace_s=0.0,
            base_backoff_s=0.01,
        )


def _range(hours_from: int, hours_to: int) -> tuple[object, object]:
    return (_START + timedelta(hours=hours_from), _START + timedelta(hours=hours_to))


@pytest.mark.asyncio
async def test_single_range_completes() -> None:
    fake = _FakeBackfill(inserted_per_chunk=7)
    result = await run_backfill_range(
        fake.deps(), symbol="BTC-USDT", interval="1h", ranges=[_range(0, 10)], resume_cursor=None
    )
    assert result.status == BackfillStatus.COMPLETED
    assert result.candles_inserted == 7
    assert fake.fetch_calls == 1
    assert fake.progress[-1].progress_pct == 100.0


@pytest.mark.asyncio
async def test_multi_chunk_aggregates_counters() -> None:
    fake = _FakeBackfill(inserted_per_chunk=5)
    result = await run_backfill_range(  # 2500h single gap > 1000-bar chunk → 3 chunks
        fake.deps(), symbol="BTC-USDT", interval="1h", ranges=[_range(0, 2500)], resume_cursor=None
    )
    assert result.status == BackfillStatus.COMPLETED
    assert fake.fetch_calls == 3
    assert result.candles_inserted == 15


@pytest.mark.asyncio
async def test_only_fetches_gap_ranges_not_covered_span() -> None:
    # Two small gaps with a large covered span between them: the covered span is
    # NOT fetched (the point of the optimization) — one chunk per gap.
    fake = _FakeBackfill(inserted_per_chunk=5)
    result = await run_backfill_range(
        fake.deps(), symbol="BTC-USDT", interval="1h", ranges=[_range(0, 5), _range(100, 105)], resume_cursor=None
    )
    assert result.status == BackfillStatus.COMPLETED
    assert fake.fetch_calls == 2  # NOT the ~100h span between the gaps
    assert result.candles_inserted == 10


@pytest.mark.asyncio
async def test_empty_ranges_completes_without_fetching() -> None:
    fake = _FakeBackfill(inserted_per_chunk=5)
    result = await run_backfill_range(fake.deps(), symbol="BTC-USDT", interval="1h", ranges=[], resume_cursor=None)
    assert result.status == BackfillStatus.COMPLETED
    assert fake.fetch_calls == 0
    assert result.candles_inserted == 0


@pytest.mark.asyncio
async def test_resume_from_cursor_skips_earlier_chunks() -> None:
    fake = _FakeBackfill(inserted_per_chunk=5)
    # Resume near the end of a 2500h gap → only the final chunk remains.
    result = await run_backfill_range(
        fake.deps(),
        symbol="BTC-USDT",
        interval="1h",
        ranges=[_range(0, 2500)],
        resume_cursor=_START + timedelta(hours=2400),
    )
    assert result.status == BackfillStatus.COMPLETED
    assert fake.fetch_calls == 1


@pytest.mark.asyncio
async def test_cancel_mid_run_returns_cancelled() -> None:
    fake = _FakeBackfill(inserted_per_chunk=5, cancel_after=1)
    result = await run_backfill_range(
        fake.deps(), symbol="BTC-USDT", interval="1h", ranges=[_range(0, 2500)], resume_cursor=None
    )
    assert result.status == BackfillStatus.CANCELLED
    assert fake.fetch_calls == 1  # one chunk ran, then cancel observed


@pytest.mark.asyncio
async def test_cap_hit_returns_partial() -> None:
    fake = _FakeBackfill(inserted_per_chunk=5)
    result = await run_backfill_range(
        fake.deps(max_candles=8), symbol="BTC-USDT", interval="1h", ranges=[_range(0, 2500)], resume_cursor=None
    )
    assert result.status == BackfillStatus.PARTIAL
    assert result.candles_inserted == 10  # stopped once cap crossed


@pytest.mark.asyncio
async def test_retryable_error_then_success_backs_off() -> None:
    fake = _FakeBackfill(inserted_per_chunk=5, fail_status=429, fail_times=2)
    result = await run_backfill_range(
        fake.deps(), symbol="BTC-USDT", interval="1h", ranges=[_range(0, 10)], resume_cursor=None
    )
    assert result.status == BackfillStatus.COMPLETED
    assert len(fake.sleeps) >= 2  # two backoff sleeps recorded (0.01, 0.02)


@pytest.mark.asyncio
async def test_non_retryable_error_fails_fast() -> None:
    fake = _FakeBackfill(fail_status=400, fail_times=99)
    result = await run_backfill_range(
        fake.deps(), symbol="BTC-USDT", interval="1h", ranges=[_range(0, 10)], resume_cursor=None
    )
    assert result.status == BackfillStatus.FAILED
    assert "binance fetch failed" in (result.error or "")
    assert fake.fetch_calls == 1  # no retries on a 400


@pytest.mark.asyncio
async def test_retry_exhaustion_fails() -> None:
    fake = _FakeBackfill(fail_status=429, fail_times=99)  # always fails
    result = await run_backfill_range(
        fake.deps(), symbol="BTC-USDT", interval="1h", ranges=[_range(0, 10)], resume_cursor=None
    )
    assert result.status == BackfillStatus.FAILED
