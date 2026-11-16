"""Background dispatcher that runs queued candle-backfill jobs.

Same ``start()`` / ``stop()`` shape as the funding/derivatives ingesters. Each
tick it reclaims crashed jobs then, while a concurrency slot is free, claims the
oldest queued job (``FOR UPDATE SKIP LOCKED``) and runs it in a child task.

Live-priority: a single ``rate_gate`` semaphore (sized for backfill only) caps
concurrent Binance calls across all backfill jobs; the live poller is on a
separate path and never blocks on it. Between chunks the runner also paces and
backs off, so backfill yields to live ingestion.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import datetime
from typing import Any

import httpx

from market_data_svc.backfill import repository
from market_data_svc.backfill.alpaca_fetch import ALPACA_DATA_URL, fetch_chunk_alpaca, store_chunk_alpaca
from market_data_svc.backfill.fetcher import endpoint_for, fetch_chunk, store_chunk
from market_data_svc.backfill.models import BackfillJob, BackfillStatus
from market_data_svc.backfill.runner import (
    ProgressUpdate,
    RunnerDeps,
    run_backfill_range,
)
from platform_models import EQUITY_EXCHANGES, get_calendar
from platform_observability import get_logger

logger = get_logger(__name__)


def _parse_gap_ranges(job: BackfillJob) -> list[tuple[datetime, datetime]]:
    """Parse the job's stored gap sub-ranges (``[[start_iso, end_iso], ...]``) into
    ``(start, end)`` datetime tuples — the missing intervals the worker fetches.

    ``create_job`` rejects requests with nothing missing, so a live job always has
    at least one gap; an empty list just means the runner completes immediately.
    """
    ranges: list[tuple[datetime, datetime]] = []
    for gap in job.gaps_remaining or []:
        if isinstance(gap, (list, tuple)) and len(gap) == 2:
            ranges.append((datetime.fromisoformat(str(gap[0])), datetime.fromisoformat(str(gap[1]))))
    return ranges


class BackfillWorker:
    """Claims and runs backfill jobs from the durable queue."""

    def __init__(
        self,
        *,
        session_factory,  # () -> async context manager yielding an AsyncSession
        clock,  # object with .now() -> aware datetime
        max_concurrent_jobs: int = 3,
        rate_concurrency: int = 2,
        max_candles_per_job: int = 2_000_000,
        poll_interval_s: float = 2.0,
        lease_seconds: float = 120.0,
        pace_s: float = 0.25,
        request_timeout_s: float = 15.0,
        alpaca_key_id: str = "",
        alpaca_secret_key: str = "",
        alpaca_feed: str = "sip",
        alpaca_adjustment: str = "raw",
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock
        self._poll_interval_s = poll_interval_s
        self._lease_seconds = lease_seconds
        self._pace_s = pace_s
        self._max_candles_per_job = max_candles_per_job
        self._request_timeout_s = request_timeout_s
        # Alpaca creds for the equity backfill path (inert if unset — equity
        # jobs then fail cleanly at fetch rather than backfilling nothing).
        self._alpaca_key_id = alpaca_key_id
        self._alpaca_secret_key = alpaca_secret_key
        self._alpaca_feed = alpaca_feed
        self._alpaca_adjustment = alpaca_adjustment
        self._rate_gate = asyncio.Semaphore(rate_concurrency)
        self._job_slots = asyncio.Semaphore(max_concurrent_jobs)
        self._stopped = asyncio.Event()
        self._loop_task: asyncio.Task[None] | None = None
        self._children: set[asyncio.Task[None]] = set()

    async def start(self) -> None:
        self._stopped.clear()
        self._loop_task = asyncio.create_task(self._run_loop())
        logger.info("backfill_worker_started")

    async def stop(self) -> None:
        self._stopped.set()
        if self._loop_task is not None:
            self._loop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._loop_task
        for child in list(self._children):
            child.cancel()
        logger.info("backfill_worker_stopped")

    async def _run_loop(self) -> None:
        while not self._stopped.is_set():
            try:
                await self._tick()
            except Exception as exc:  # never let the dispatcher die
                logger.warning("backfill_worker_tick_error", error=str(exc))
            await asyncio.sleep(self._poll_interval_s)

    async def _tick(self) -> None:
        now = self._clock.now()
        async with self._session_factory() as session:
            reclaimed = await repository.reclaim_stale(session, now=now)
        if reclaimed:
            logger.info("backfill_jobs_reclaimed", count=reclaimed)

        # Claim while slots are free.
        while not self._stopped.is_set() and self._job_slots.locked() is False:
            if not await self._try_acquire_slot():
                break
            async with self._session_factory() as session:
                job = await repository.claim_next_queued(
                    session, now=self._clock.now(), lease_seconds=self._lease_seconds
                )
            if job is None:
                self._job_slots.release()
                break
            child = asyncio.create_task(self._run_job_guarded(job))
            self._children.add(child)
            child.add_done_callback(self._children.discard)

    async def _try_acquire_slot(self) -> bool:
        try:
            await asyncio.wait_for(self._job_slots.acquire(), timeout=0.001)
            return True
        except TimeoutError:
            return False

    async def _run_job_guarded(self, job: BackfillJob) -> None:
        try:
            await self._run_job(job)
        except Exception as exc:
            logger.warning("backfill_job_crashed", job_id=job.id, error=str(exc))
            with contextlib.suppress(Exception):
                async with self._session_factory() as session:
                    await repository.mark_terminal(
                        session,
                        job.id,
                        status=BackfillStatus.FAILED,
                        fetched=job.candles_fetched,
                        inserted=job.candles_inserted,
                        skipped=job.candles_skipped,
                        gaps_remaining_json=json.dumps([]),
                        error=f"worker crash: {exc!s}"[:500],
                        now=self._clock.now(),
                    )
        finally:
            self._job_slots.release()

    async def _run_job(self, job: BackfillJob) -> None:
        is_equity = job.exchange in EQUITY_EXCHANGES
        logger.info(
            "backfill_job_started",
            job_id=job.id,
            symbol=job.symbol,
            interval=job.interval,
            exchange=job.exchange,
            market_type=job.market_type,
            resume=job.cursor_open_time is not None,
        )

        # Venue selection: equity venues fetch session-gapped bars from Alpaca;
        # crypto venues fetch klines from Binance. The runner treats rows opaquely
        # (fetch → store), so the two paths just need self-consistent fetch+store.
        if is_equity:
            base_url = ALPACA_DATA_URL
            headers = {
                "APCA-API-KEY-ID": self._alpaca_key_id,
                "APCA-API-SECRET-KEY": self._alpaca_secret_key,
            }
            calendar = get_calendar(job.exchange)
        else:
            endpoint = endpoint_for(job.market_type)
            base_url = endpoint.base_url
            headers = {}

        async with httpx.AsyncClient(base_url=base_url, headers=headers, timeout=self._request_timeout_s) as client:
            if is_equity:

                async def _fetch(symbol: str, interval: str, start_ms: int, end_ms: int) -> list[Any]:
                    return await fetch_chunk_alpaca(
                        client,
                        symbol=symbol,
                        interval=interval,
                        start_ms=start_ms,
                        end_ms=end_ms,
                        feed=self._alpaca_feed,
                        adjustment=self._alpaca_adjustment,
                    )

                async def _store(rows: list[Any], now_ms: int) -> Any:
                    async with self._session_factory() as session:
                        return await store_chunk_alpaca(
                            session,
                            rows,
                            symbol=job.symbol,
                            interval=job.interval,
                            exchange=job.exchange,
                            now_ms=now_ms,
                            calendar=calendar,
                        )
            else:

                async def _fetch(symbol: str, interval: str, start_ms: int, end_ms: int) -> list[Any]:
                    return await fetch_chunk(
                        client, endpoint, symbol=symbol, interval=interval, start_ms=start_ms, end_ms=end_ms
                    )

                async def _store(rows: list[Any], now_ms: int) -> Any:
                    async with self._session_factory() as session:
                        return await store_chunk(
                            session,
                            rows,
                            symbol=job.symbol,
                            interval=job.interval,
                            exchange=endpoint.exchange,
                            now_ms=now_ms,
                        )

            async def _save(update: ProgressUpdate) -> None:
                async with self._session_factory() as session:
                    await repository.save_progress(
                        session,
                        job.id,
                        cursor=update.cursor_open_time,
                        fetched=update.candles_fetched,
                        inserted=update.candles_inserted,
                        skipped=update.candles_skipped,
                        progress_pct=update.progress_pct,
                        now=self._clock.now(),
                        lease_seconds=self._lease_seconds,
                    )

            async def _cancelled() -> bool:
                async with self._session_factory() as session:
                    status = await repository.get_status(session, job.id)
                # Stop if cancelled, or if a stale-reclaim/pause moved us off 'running'.
                return status != BackfillStatus.RUNNING

            deps = RunnerDeps(
                fetch_chunk=_fetch,
                store_chunk=_store,
                save_progress=_save,
                is_cancelled=_cancelled,
                now_ms=lambda: int(self._clock.now().timestamp() * 1000),
                sleep=asyncio.sleep,
                rate_gate=self._rate_gate,
                max_candles=self._max_candles_per_job,
                pace_s=self._pace_s,
            )

            # Fetch ONLY the missing sub-ranges (the gaps computed at plan time),
            # not the covered span between them.
            ranges = _parse_gap_ranges(job)

            result = await run_backfill_range(
                deps,
                symbol=job.symbol,
                interval=job.interval,
                ranges=ranges,
                resume_cursor=job.cursor_open_time,
            )

        # Persist terminal state only if we still own the job (status == running).
        # A cancel or stale-reclaim already changed status; don't clobber it.
        async with self._session_factory() as session:
            current = await repository.get_status(session, job.id)
            if current != BackfillStatus.RUNNING:
                logger.info("backfill_job_yielded", job_id=job.id, status=current, run_status=result.status)
                return
            gaps_json = (
                json.dumps([])
                if result.status == BackfillStatus.COMPLETED
                else json.dumps([[result.cursor_open_time.isoformat(), job.requested_end.isoformat()]])
            )
            await repository.mark_terminal(
                session,
                job.id,
                status=result.status,
                fetched=result.candles_fetched,
                inserted=result.candles_inserted,
                skipped=result.candles_skipped,
                gaps_remaining_json=gaps_json,
                error=result.error,
                now=self._clock.now(),
            )
        logger.info(
            "backfill_job_finished",
            job_id=job.id,
            status=result.status,
            inserted=result.candles_inserted,
            skipped=result.candles_skipped,
        )
