"""Outcome labeler — the shadow evaluator that scores calibration.

For each published signal whose horizon has elapsed, fetch the price path over
[observed_at, as_of + horizon], decide whether the warned-of adverse move
materialized, and write a Brier-scored outcome. Aggregated over time this tells
us whether the LLM's confidence is calibrated — the gate for any future
promotion off shadow.

The price fetcher is injected (a callable returning ``(ref_price, low)`` for a
symbol/window, or None), so the labeling logic is unit-testable without market
data. ``make_candle_price_fetcher`` provides a Postgres-backed implementation.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.calibration import adverse_move_occurred, brier_score, realized_drawdown
from llm_research_svc.observability import brier_gauge
from llm_research_svc.store.base import OutcomeRecord
from platform_observability import get_logger

logger = get_logger(__name__)

# (symbol, start, end) -> (ref_price, low_over_window) or None if unavailable.
PriceFetcher = Callable[[str, datetime, datetime], Awaitable[tuple[float, float] | None]]


def _first_symbol(raw: Any) -> str | None:
    symbols = json.loads(raw) if isinstance(raw, str) else raw
    if isinstance(symbols, list) and symbols:
        return str(symbols[0])
    return None


class OutcomeWorker:
    """Labels matured signals with a realized outcome + Brier score."""

    def __init__(
        self,
        *,
        store: Any,
        price_fetcher: PriceFetcher,
        horizon_hours: int,
        adverse_threshold_pct: float,
    ) -> None:
        self._store = store
        self._price_fetcher = price_fetcher
        self._horizon_hours = horizon_hours
        self._threshold = adverse_threshold_pct

    async def run_once(self) -> int:
        """Label all matured, unlabeled signals. Returns the count labeled."""
        pending = await self._store.signals_needing_outcomes(horizon_hours=self._horizon_hours)
        labeled = 0
        for row in pending:
            outcome = await self._label(row)
            await self._store.record_outcome(outcome)
            # Only scoreable outcomes carry a Brier — never feed an unscoreable
            # (symbol-less / no-price) signal into the calibration gauge.
            if outcome.scoreable and outcome.brier is not None:
                brier_gauge.labels(event_type=str(row.get("event_type", "unknown"))).set(outcome.brier)
            labeled += 1
        if labeled:
            logger.info("outcomes_labeled", count=labeled)
        return labeled

    async def _label(self, row: dict[str, Any]) -> OutcomeRecord:
        confidence = float(row["confidence"])
        observed_at: datetime = row["observed_at"]
        as_of: datetime = row["as_of"]
        horizon_end = as_of + timedelta(hours=self._horizon_hours)
        symbol = _first_symbol(row.get("symbols"))

        # Unscoreable: no symbol to price (macro/regulatory), or no candle data
        # over the horizon. Record a terminal row with NULL metrics rather than
        # fabricating adverse=False — the latter would poison the Brier score.
        fetched = await self._price_fetcher(symbol, observed_at, horizon_end) if symbol is not None else None
        if fetched is None:
            return OutcomeRecord(
                signal_id=str(row["signal_id"]),
                horizon_end=horizon_end,
                adverse=None,
                realized_return=None,
                brier=None,
                scoreable=False,
            )

        ref_price, low = fetched
        adverse = adverse_move_occurred(ref_price=ref_price, low_over_horizon=low, threshold_pct=self._threshold)
        realized = realized_drawdown(ref_price=ref_price, low_over_horizon=low)
        return OutcomeRecord(
            signal_id=str(row["signal_id"]),
            horizon_end=horizon_end,
            adverse=adverse,
            realized_return=realized,
            brier=brier_score(confidence, adverse),
            scoreable=True,
        )


def make_candle_price_fetcher(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    interval: str = "1h",
) -> PriceFetcher:
    """Postgres candle price fetcher over ``market_data.candles`` (migration 0002).

    Filters ``exchange = 'binance'`` per platform convention (mixed-venue rows
    otherwise corrupt the price path). ``ref_price`` is the first bar's open;
    ``low`` is the min low across the window.
    """

    async def fetch(symbol: str, start: datetime, end: datetime) -> tuple[float, float] | None:
        async with session_factory() as session:
            result = await session.execute(
                text(
                    """
                    SELECT open, low
                    FROM market_data.candles
                    WHERE symbol = :symbol
                      AND exchange = 'binance'
                      AND interval = :interval
                      AND close_time BETWEEN :start AND :end
                    ORDER BY close_time ASC
                    """
                ),
                {"symbol": symbol, "interval": interval, "start": start, "end": end},
            )
            rows = list(result)
        if not rows:
            return None
        ref_price = float(rows[0].open)
        low = min(float(r.low) for r in rows)
        return ref_price, low

    return fetch
