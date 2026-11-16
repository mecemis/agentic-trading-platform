"""Scores production squeeze forecasts once their horizon has elapsed.

This is the part that keeps the surface honest. The offline walk-forward study
in ``scripts/research/2026-08-squeeze-calibration/`` ends the day it is run;
everything after that is unverified unless production grades its own forecasts.
So every snapshot written by ``scorer`` gets labelled here when its window
closes, and scored with a **Brier score** against whatever probability it
claimed at the time.

Three design choices are load-bearing:

**The label comes from ``logic.label_squeeze_event``**, the same definition the
calibration study fitted against. A second copy here would drift, and the drift
would be invisible: the monitor would keep reporting a healthy Brier score for
an event that is no longer the event the model was trained on.

**Unresolvable snapshots stay unlabelled, never False.** A missing forward
candle means "not yet", and recording it as "the squeeze did not happen" would
manufacture a stream of fake misses that quietly drags the measured skill down.

**Uncalibrated snapshots are still labelled.** They carry no probability, so
they get no Brier score, but the realised outcome is recorded anyway — that is
what makes it possible to check afterwards whether the heuristic ordering was
picking anything up, without which the heuristic mode could never graduate.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.squeeze.logic import Direction, label_squeeze_event
from market_data_svc.squeeze.model import HORIZONS
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

#: How far back to look for snapshots still awaiting a label. Bounded so a long
#: outage does not turn one tick into an unbounded backfill.
MAX_LOOKBACK_DAYS = 14

_PENDING_SQL = text(
    """
    SELECT s.ts, s.exchange, s.symbol, s.direction, s.p_squeeze_24h, s.p_squeeze_72h,
           s.evidence
    FROM market_data.squeeze_scores s
    LEFT JOIN market_data.squeeze_outcomes o
           ON o.exchange = s.exchange AND o.symbol = s.symbol
          AND o.direction = s.direction AND o.ts = s.ts
          AND o.horizon_hours = :horizon
    WHERE s.ts >= :since
      AND s.ts <= :until
      AND o.ts IS NULL
    ORDER BY s.ts
    LIMIT :limit
    """
)

_FORWARD_SQL = text(
    """
    SELECT c.open_time, c.high, c.low
    FROM market_data.candles c
    WHERE c.exchange = :exchange AND c.symbol = :symbol AND c.interval = '1h'
      AND c.open_time > :ts AND c.open_time <= :end_ts
    ORDER BY c.open_time
    """
)

_FORWARD_OI_SQL = text(
    """
    SELECT DISTINCT ON (time_bucket('1 hour', ts))
           time_bucket('1 hour', ts) AS bucket, oi_usd
    FROM market_data.derivatives_metrics
    WHERE exchange = :exchange AND symbol = :symbol
      AND ts >= :ts AND ts < :end_ts + INTERVAL '1 hour'
    ORDER BY time_bucket('1 hour', ts), ts DESC
    """
)

_INSERT_OUTCOME_SQL = text(
    """
    INSERT INTO market_data.squeeze_outcomes
        (ts, exchange, symbol, direction, horizon_hours, realized, probability,
         brier, max_move_pct, oi_drop_pct, labeled_at)
    VALUES (:ts, :exchange, :symbol, :direction, :horizon_hours, :realized, :probability,
            :brier, :max_move_pct, :oi_drop_pct, :labeled_at)
    ON CONFLICT (exchange, symbol, direction, horizon_hours, ts) DO NOTHING
    """
)


def brier_score(probability: float, realized: bool) -> float:
    """Mean squared error of a probabilistic forecast. Lower is better."""
    return (probability - (1.0 if realized else 0.0)) ** 2


async def label_snapshot(
    executor: AsyncExecutor,
    *,
    exchange: str,
    symbol: str,
    direction: Direction,
    ts: datetime,
    horizon: int,
    atr_pct: float,
    entry_close: float,
) -> tuple[bool, float, float] | None:
    """Resolve one snapshot. None when the forward window is not complete yet."""
    end_ts = ts + timedelta(hours=horizon)
    candle_rows = list(
        await executor.execute(_FORWARD_SQL, {"exchange": exchange, "symbol": symbol, "ts": ts, "end_ts": end_ts})
    )
    if len(candle_rows) < horizon:
        return None

    oi_rows = list(
        await executor.execute(_FORWARD_OI_SQL, {"exchange": exchange, "symbol": symbol, "ts": ts, "end_ts": end_ts})
    )
    if len(oi_rows) < horizon + 1:
        return None

    highs = [float(r.high) for r in candle_rows]
    lows = [float(r.low) for r in candle_rows]
    oi_series = [float(r.oi_usd or 0.0) for r in oi_rows]

    realized = label_squeeze_event(
        entry_close=entry_close,
        forward_highs=highs,
        forward_lows=lows,
        oi_from_entry=oi_series,
        atr_pct=atr_pct,
        direction=direction,
    )
    if realized is None:
        return None

    if direction == "short":
        max_move = (max(highs) / entry_close - 1.0) * 100.0
    else:
        max_move = (1.0 - min(lows) / entry_close) * 100.0
    peak = max(oi_series) if oi_series else 0.0
    trough = min(oi_series) if oi_series else 0.0
    oi_drop = (1.0 - trough / peak) * 100.0 if peak > 0 else 0.0
    return realized, max_move, oi_drop


class SqueezeOutcomeWorker:
    """Periodically labels matured snapshots and records their Brier score."""

    def __init__(
        self,
        *,
        interval_s: float = 3600.0,
        batch_limit: int = 500,
        max_lookback_days: int = MAX_LOOKBACK_DAYS,
    ) -> None:
        self._interval_s = interval_s
        self._batch_limit = batch_limit
        self._max_lookback_days = max_lookback_days
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        if self._running:
            logger.warning("squeeze_outcome_worker_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="squeeze-outcome-worker")
        logger.info("squeeze_outcome_worker_started", interval_s=self._interval_s)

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
        logger.info("squeeze_outcome_worker_stopped")

    async def _loop(self) -> None:
        clock = get_clock()
        try:
            while self._running:
                await self.label_once()
                await clock.sleep(self._interval_s)
        except asyncio.CancelledError:
            logger.debug("squeeze_outcome_worker_cancelled")
        except Exception:
            logger.exception("squeeze_outcome_worker_loop_error")

    async def label_once(self) -> int:
        """Label every matured, unlabelled snapshot. Returns rows written."""
        now = get_clock().now()
        written = 0
        pending = 0
        for horizon in HORIZONS:
            since = now - timedelta(days=self._max_lookback_days)
            until = now - timedelta(hours=horizon)
            try:
                async with get_session() as session:
                    rows = list(
                        await session.execute(
                            _PENDING_SQL,
                            {
                                "horizon": horizon,
                                "since": since,
                                "until": until,
                                "limit": self._batch_limit,
                            },
                        )
                    )
                    outcomes: list[dict[str, Any]] = []
                    for row in rows:
                        evidence = row.evidence or {}
                        features = evidence.get("features") or {}
                        atr_pct = features.get("atr_pct")
                        entry_close = evidence.get("last_close")
                        if not atr_pct or not entry_close:
                            continue
                        resolved = await label_snapshot(
                            session,
                            exchange=row.exchange,
                            symbol=row.symbol,
                            direction=row.direction,
                            ts=row.ts,
                            horizon=horizon,
                            atr_pct=float(atr_pct),
                            entry_close=float(entry_close),
                        )
                        if resolved is None:
                            pending += 1
                            continue
                        realized, max_move, oi_drop = resolved
                        probability = row.p_squeeze_24h if horizon == 24 else row.p_squeeze_72h
                        probability = None if probability is None else float(probability)
                        outcomes.append(
                            {
                                "ts": row.ts,
                                "exchange": row.exchange,
                                "symbol": row.symbol,
                                "direction": row.direction,
                                "horizon_hours": horizon,
                                "realized": realized,
                                "probability": probability,
                                "brier": None if probability is None else brier_score(probability, realized),
                                "max_move_pct": round(max_move, 4),
                                "oi_drop_pct": round(oi_drop, 4),
                                "labeled_at": now,
                            }
                        )
                    if outcomes:
                        await session.execute(_INSERT_OUTCOME_SQL, outcomes)
                        await session.commit()
                        written += len(outcomes)
            except Exception:
                logger.exception("squeeze_outcome_label_error", horizon=horizon)

        if written or pending:
            logger.info("squeeze_outcomes_labeled", written=written, awaiting_data=pending)
        return written
