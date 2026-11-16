"""Hourly sweep that scores the universe and records what it forecast.

Two jobs, and the second is easy to miss:

1. Feed the ranked table. Scoring 120 symbols × 2 directions inside a request
   would be unusable; the sweep does it once an hour and the API reads rows.
2. **Create the audit trail.** A forecast that is not written down cannot be
   scored later. The snapshots this worker persists are the only thing that
   will ever let anyone check whether the surface was right — the offline
   walk-forward study stops the day it is run, and production drift after that
   is invisible without this.

Symbols with too little history are skipped, not defaulted: a new listing has
no trailing distribution, and inventing one would put fabricated readings at the
top of a table sorted by extremeness. That skip is counted and logged so a
universe that is quietly mostly-unscoreable is visible.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import TYPE_CHECKING, Any

from market_data_svc.candle_query import CandleQueryError
from market_data_svc.squeeze import repository, service
from market_data_svc.squeeze.logic import SqueezeComputationError
from market_data_svc.squeeze.model import SqueezeModel
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

logger = get_logger(__name__)

_DIRECTIONS = ("short", "long")


class SqueezeScorer:
    """Periodically scores the tracked universe into ``squeeze_scores``."""

    def __init__(
        self,
        *,
        symbol_source: Callable[[], Iterable[str]],
        exchange: str = "binance",
        liquidation_exchange: str = "bybit",
        interval_s: float = 3600.0,
        model: SqueezeModel | None = None,
        max_concurrency: int = 4,
        universe_ready: Callable[[], bool] | None = None,
        startup_grace_s: float = 180.0,
        readiness_poll_s: float = 5.0,
    ) -> None:
        self._symbol_source = symbol_source
        self._universe_ready = universe_ready
        self._startup_grace_s = startup_grace_s
        self._readiness_poll_s = readiness_poll_s
        self._exchange = exchange
        self._liquidation_exchange = liquidation_exchange
        self._interval_s = interval_s
        self._model = model
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        if self._running:
            logger.warning("squeeze_scorer_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="squeeze-scorer")
        logger.info(
            "squeeze_scorer_started",
            interval_s=self._interval_s,
            calibrated=self._model is not None,
            model_version=self._model.version if self._model else None,
        )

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
        logger.info("squeeze_scorer_stopped")

    async def _await_universe(self) -> None:
        """Block the first sweep until the scan universe is populated.

        The scorer and the derivatives ingester start together, and the
        ingester's first poll takes tens of seconds to resolve ~120 symbols.
        Sweeping immediately produced a snapshot covering only the 8-symbol
        core — and then, on an hourly interval, nothing better for another
        hour. The ranked table was 93% empty after every restart.

        Bounded by ``startup_grace_s`` so a venue outage delays the first sweep
        rather than cancelling it forever: a core-only scan beats no scan.
        """
        if self._universe_ready is None:
            return
        clock = get_clock()
        waited = 0.0
        while self._running and waited < self._startup_grace_s:
            if self._universe_ready():
                return
            await clock.sleep(self._readiness_poll_s)
            waited += self._readiness_poll_s
        if self._running:
            logger.warning(
                "squeeze_universe_not_ready",
                waited_s=waited,
                proceeding_with=len(list(self._symbol_source())),
            )

    async def _loop(self) -> None:
        clock = get_clock()
        try:
            await self._await_universe()
            while self._running:
                await self.sweep_once()
                await clock.sleep(self._interval_s)
        except asyncio.CancelledError:
            logger.debug("squeeze_scorer_cancelled")
        except Exception:
            logger.exception("squeeze_scorer_loop_error")

    async def sweep_once(self) -> int:
        """Score every symbol × direction and persist. Returns rows written."""
        now = get_clock().now()
        symbols = list(self._symbol_source())
        if not symbols:
            logger.warning("squeeze_sweep_empty_universe")
            return 0

        tasks = [
            self._score_one(symbol=symbol, direction=direction, now=now)
            for symbol in symbols
            for direction in _DIRECTIONS
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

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
                logger.exception("squeeze_sweep_persist_error", rows=len(rows))
                written = 0

        logger.info(
            "squeeze_sweep_complete",
            symbols=len(symbols),
            written=written,
            skipped_insufficient_history=skipped,
            failed=failed,
        )
        return written

    async def _score_one(self, *, symbol: str, direction: str, now: datetime) -> dict[str, Any] | None:
        """One symbol/direction. None when there is not enough history to score."""
        async with self._semaphore:
            try:
                async with get_session() as session:
                    scored = await service.score_symbol(
                        session,
                        symbol=symbol,
                        exchange=self._exchange,
                        liquidation_exchange=self._liquidation_exchange,
                        direction=direction,  # type: ignore[arg-type]
                        now=now,
                        model=self._model,
                    )
            except (SqueezeComputationError, CandleQueryError):
                return None
            return service.to_snapshot_row(scored)
