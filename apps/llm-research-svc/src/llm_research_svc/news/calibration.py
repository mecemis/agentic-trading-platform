"""News-analysis calibration: score stated confidence against realized returns.

For every completed AI analysis, each per-asset impact makes a falsifiable
claim: *direction D with confidence C over horizon H*. Once H elapses, this
worker fetches the realized forward return from ``market_data.candles``
(exchange='binance' — mixed-venue rows corrupt the price path), decides whether
the direction call hit, and Brier-scores the stated confidence. Aggregated,
this answers "when the model says 0.8, is it right ~80% of the time?" —
mirroring the shadow-signal evaluator (`outcome_worker.py`).

Scoring rules (deliberately conservative):

* ``neutral`` / ``uncertain`` calls are **unscoreable** — they make no
  directional claim to falsify. Recorded with a reason, never Brier-scored.
* Assets outside the configured pair universe are unscoreable (no price path).
* Missing candle data → unscoreable, never fabricated.
* Hit = sign agreement: bullish-ish calls hit iff return > 0, bearish-ish iff
  return < 0. No magnitude threshold in v1 (documented limitation).

The operator's direction verdict (``news.feedback``) is snapshotted onto the
outcome row so model-vs-market and model-vs-operator agreement are comparable.
Pure functions are separated from I/O for unit-testability.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.calibration import brier_score
from llm_research_svc.news.models import AnalysisDirection, ImpactHorizon
from llm_research_svc.news.observability import news_analysis_brier, news_calibration_labels_total
from llm_research_svc.news.store import PostgresNewsStore
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

# Stated impact horizon → evaluation window.
HORIZON_HOURS: dict[ImpactHorizon, int] = {
    ImpactHorizon.IMMEDIATE: 4,
    ImpactHorizon.INTRADAY: 24,
    ImpactHorizon.DAYS_1_3: 72,
    ImpactHorizon.WEEKS_1_2: 336,
    ImpactHorizon.LONGER_TERM: 720,
}

_BULLISH = {AnalysisDirection.BULLISH, AnalysisDirection.STRONGLY_BULLISH}
_BEARISH = {AnalysisDirection.BEARISH, AnalysisDirection.STRONGLY_BEARISH}

# Accept a close up to this stale when reading the price at a timestamp.
_PRICE_STALENESS_H = 6

# (symbol, at) -> latest 1h close at/just before `at`, or None.
PriceAtFetcher = Callable[[str, datetime], Awaitable[float | None]]


def direction_hit(direction: AnalysisDirection, realized_return: float) -> bool | None:
    """Whether the direction call realized. None = non-directional (unscoreable)."""
    if direction in _BULLISH:
        return realized_return > 0
    if direction in _BEARISH:
        return realized_return < 0
    return None


@dataclass(frozen=True, slots=True)
class OutcomeRow:
    """One labeled (analysis, asset) outcome, ready for persistence."""

    analysis_id: str
    asset: str
    symbol: str | None
    direction: str
    confidence: float
    impact_horizon: str
    anchored_at: datetime
    horizon_end: datetime
    price_start: float | None = None
    price_end: float | None = None
    realized_return: float | None = None
    direction_hit: bool | None = None
    brier: float | None = None
    scoreable: bool = False
    unscoreable_reason: str = ""
    operator_verdict: str | None = None


class NewsCalibrationWorker:
    """Labels matured analysis asset-impacts with realized outcomes."""

    def __init__(
        self,
        *,
        store: PostgresNewsStore,
        price_at: PriceAtFetcher,
        universe: list[str],
    ) -> None:
        self._store = store
        self._price_at = price_at
        self._pair_by_asset = {pair.split("-", 1)[0].upper(): pair for pair in universe}

    async def run_once(self) -> int:
        """Label all due, unlabeled asset impacts. Returns rows written."""
        now = get_clock().now()
        pending = await self._store.analyses_needing_outcomes()
        written = 0
        for analysis in pending:
            try:
                written += await self._label_analysis(analysis, now)
            except Exception as exc:  # noqa: BLE001 — one bad analysis must not kill the pass
                logger.warning(
                    "news_calibration_label_failed",
                    analysis_id=str(analysis.get("analysis_id")),
                    error=str(exc),
                )
        if written:
            logger.info("news_calibration_labeled", count=written)
        return written

    async def _label_analysis(self, analysis: dict[str, Any], now: datetime) -> int:
        analysis_id = str(analysis["analysis_id"])
        anchored_at: datetime = analysis["completed_at"]
        labeled_assets = {str(a).upper() for a in (analysis.get("labeled_assets") or [])}
        impacts = (analysis.get("result") or {}).get("primary_assets", [])
        verdict = await self._store.analysis_operator_verdict(analysis_id)

        written = 0
        for impact in impacts:
            asset = str(impact.get("symbol", "")).upper()
            if not asset or asset in labeled_assets:
                continue
            row = await self._label_impact(analysis_id, asset, impact, anchored_at, now, verdict)
            if row is None:
                continue  # not due yet
            if await self._store.record_analysis_outcome(row):
                written += 1
                outcome = "scored" if row.scoreable else "unscoreable"
                news_calibration_labels_total.labels(result=outcome).inc()
                if row.scoreable and row.brier is not None:
                    news_analysis_brier.labels(horizon=row.impact_horizon).set(row.brier)
        return written

    async def _label_impact(
        self,
        analysis_id: str,
        asset: str,
        impact: dict[str, Any],
        anchored_at: datetime,
        now: datetime,
        operator_verdict: str | None,
    ) -> OutcomeRow | None:
        try:
            horizon = ImpactHorizon(str(impact.get("impact_horizon")))
            direction = AnalysisDirection(str(impact.get("direction")))
            confidence = float(impact.get("confidence", 0.0))
        except ValueError:
            # Stored result predates / violates the current enums — record as
            # unscoreable rather than crashing the pass.
            horizon = ImpactHorizon.INTRADAY
            direction = AnalysisDirection.UNCERTAIN
            confidence = 0.0
        horizon_end = anchored_at + timedelta(hours=HORIZON_HOURS[horizon])
        if horizon_end > now:
            return None  # not matured yet

        base = OutcomeRow(
            analysis_id=analysis_id,
            asset=asset,
            symbol=self._pair_by_asset.get(asset),
            direction=direction.value,
            confidence=confidence,
            impact_horizon=horizon.value,
            anchored_at=anchored_at,
            horizon_end=horizon_end,
            operator_verdict=operator_verdict,
        )

        if direction not in _BULLISH and direction not in _BEARISH:
            return _unscoreable(base, "non_directional")
        pair = base.symbol
        if pair is None:
            return _unscoreable(base, "no_platform_pair")

        price_start = await self._price_at(pair, anchored_at)
        price_end = await self._price_at(pair, horizon_end)
        if price_start is None or price_end is None or price_start <= 0:
            return _unscoreable(base, "no_price_data")

        realized = (price_end - price_start) / price_start
        hit = direction_hit(direction, realized)
        assert hit is not None  # directional by the guard above
        return replace(
            base,
            price_start=price_start,
            price_end=price_end,
            realized_return=realized,
            direction_hit=hit,
            brier=brier_score(confidence, hit),
            scoreable=True,
        )


def _unscoreable(base: OutcomeRow, reason: str) -> OutcomeRow:
    return replace(base, scoreable=False, unscoreable_reason=reason)


def make_price_at_fetcher(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    interval: str = "1h",
) -> PriceAtFetcher:
    """Latest binance 1h close at/just before a timestamp (bounded staleness)."""

    async def fetch(symbol: str, at: datetime) -> float | None:
        async with session_factory() as session:
            result = await session.execute(
                text(
                    """
                    SELECT close
                    FROM market_data.candles
                    WHERE symbol = :symbol
                      AND exchange = 'binance'
                      AND interval = :interval
                      AND close_time <= :at
                      AND close_time >= :not_before
                    ORDER BY close_time DESC
                    LIMIT 1
                    """
                ),
                {
                    "symbol": symbol,
                    "interval": interval,
                    "at": at,
                    "not_before": at - timedelta(hours=_PRICE_STALENESS_H),
                },
            )
            row = result.first()
        return float(row[0]) if row is not None else None

    return fetch
