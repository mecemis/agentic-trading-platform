"""Hourly sweep of the US-equity squeeze universe.

The crypto twin of this worker also creates the calibration audit trail — it
records what was forecast so an outcome worker can score it later. This one
records nothing to be scored against, because there is no equity probability to
be right or wrong: the score orders symbols and says so.

What it does share is the reason for persisting at all: scoring the universe
inside a request would be unusable, and the ranked table has to show what was
computed at snapshot time rather than a re-derivation that has since moved.

Short direction only. A long flush needs a crowded long side, and equities
publish nothing per symbol that measures one.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from market_data_svc.candle_query import CandleQueryError
from market_data_svc.equity_short.universe import wait_for_universe
from market_data_svc.squeeze import repository, service
from market_data_svc.squeeze.logic import SqueezeComputationError
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

EXCHANGE = "alpaca"


class EquitySqueezeScorer:
    """Periodically scores the derived equity universe into ``squeeze_scores``."""

    def __init__(
        self,
        *,
        universe_source: Callable[[], Awaitable[list[str]]],
        exchange: str = EXCHANGE,
        interval_s: float = 3_600.0,
        max_concurrency: int = 4,
        bars_ready: asyncio.Event | None = None,
        bars_ready_timeout_s: float = 900.0,
    ) -> None:
        self._universe_source = universe_source
        #: The bar hydrator's first-cycle signal. None when no hydrator runs
        #: (no Alpaca keys), in which case the sweep proceeds and honestly
        #: reports that every symbol lacks history.
        self._bars_ready = bars_ready
        self._bars_ready_timeout_s = bars_ready_timeout_s
        self._exchange = exchange
        self._interval_s = interval_s
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        if self._running:
            logger.warning("equity_squeeze_scorer_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="equity-squeeze-scorer")
        logger.info("equity_squeeze_scorer_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 — shutdown swallow
                pass
            self._task = None
        logger.info("equity_squeeze_scorer_stopped")

    async def _loop(self) -> None:
        clock = get_clock()
        try:
            # The FINRA pull starts at the same moment this does and takes ~25s.
            # Without the wait the first sweep found an empty universe, skipped,
            # and left the equity tab blank for a whole interval.
            await wait_for_universe(self._universe_source, worker="equity_squeeze_scorer")
            await self._await_bars()
            while self._running:
                await self.sweep_once()
                await clock.sleep(self._interval_s)
        except asyncio.CancelledError:
            logger.debug("equity_squeeze_scorer_cancelled")
        except Exception:
            logger.exception("equity_squeeze_scorer_loop_error")

    async def _await_bars(self) -> None:
        """Hold the first sweep until the universe's bars have been fetched once.

        Hydrating 100 symbols takes minutes. Sweeping before it finishes scores
        nothing — every symbol is skipped for insufficient history — and then
        waits a full interval to try again, which is how the equity tab stayed
        empty for an hour after its first deploys.

        Bounded, and the timeout is logged: a hydrator wedged on a bad feed
        should delay the first sweep, not cancel scanning forever.
        """
        if self._bars_ready is None:
            return
        try:
            await asyncio.wait_for(self._bars_ready.wait(), timeout=self._bars_ready_timeout_s)
        except TimeoutError:
            logger.warning("equity_squeeze_bars_wait_timeout", waited_s=self._bars_ready_timeout_s)

    async def sweep_once(self) -> int:
        """Score the current universe and persist. Returns rows written."""
        now = get_clock().now()
        symbols = await self._universe_source()
        if not symbols:
            # Normal before the first FINRA pull lands; not an error, and saying
            # so keeps an empty equity tab explainable from the logs.
            logger.info("equity_squeeze_sweep_skipped", reason="empty_universe")
            return 0

        results = await asyncio.gather(
            *(self._score_one(symbol=symbol, now=now) for symbol in symbols),
            return_exceptions=True,
        )

        rows = []
        skipped = 0
        failed = 0
        for result in results:
            if isinstance(result, BaseException):
                failed += 1
            elif result is None:
                skipped += 1
            else:
                rows.append(result)

        written = 0
        if rows:
            try:
                async with get_session() as session:
                    written = await repository.insert_scores(session, rows)
                    await session.commit()
            except Exception:
                logger.exception("equity_squeeze_persist_error", rows=len(rows))
                written = 0

        logger.info(
            "equity_squeeze_sweep_complete",
            symbols=len(symbols),
            written=written,
            skipped_insufficient_history=skipped,
            failed=failed,
        )
        return written

    async def _score_one(self, *, symbol: str, now: datetime) -> dict[str, Any] | None:
        """One symbol, or None when it has too little history to say anything."""
        async with self._semaphore:
            try:
                async with get_session() as session:
                    scored = await service.score_equity_symbol(
                        session,
                        symbol=symbol,
                        exchange=self._exchange,
                        direction="short",
                        now=now,
                    )
            except (SqueezeComputationError, CandleQueryError):
                # A universe member whose bars have not been hydrated yet. Skipped
                # rather than defaulted: inventing a trailing distribution would
                # put fabricated readings at the top of a table sorted by
                # extremeness.
                return None
        return service.to_snapshot_row(scored)
