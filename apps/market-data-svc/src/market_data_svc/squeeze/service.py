"""Composition of repository reads + pure scoring into one symbol's read.

Kept separate from ``routes`` so the background scorer and the HTTP detail
endpoint share exactly one code path. If they diverged, the ranked table and the
detail drawer could disagree about the same symbol at the same instant — the
kind of inconsistency that destroys trust in a surface whose only job is to be
believed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from market_data_svc.candle_query import AsyncExecutor, CandleRow, build_query, fetch_candles
from market_data_svc.squeeze import repository
from market_data_svc.squeeze.logic import (
    Direction,
    SqueezeComputationError,
    SqueezeRead,
    Tape,
    compute_squeeze_read,
)
from market_data_svc.squeeze.model import HORIZONS, Prediction, SqueezeModel

#: Hours of history pulled for the trailing statistics. 30 days of hourly bars
#: matches the z-score/percentile window in ``logic``.
LOOKBACK_HOURS = 720
#: Realised-liquidation aggregation window.
LIQUIDATION_WINDOW_HOURS = 24
CANDLE_INTERVAL = "1h"


@dataclass(frozen=True)
class ScoredSymbol:
    """A read plus whatever the calibrated layer could add to it."""

    symbol: str
    exchange: str
    read: SqueezeRead
    probabilities: dict[int, Prediction]
    base_rates: dict[int, float | None]
    model_version: str | None
    calibrated: bool
    computed_at: datetime
    #: Conditional move size measured at scoring time. Crypto leaves this None
    #: and the API derives it from ``atr_pct`` (a pure function of two measured
    #: constants). Equities MEASURE it from the symbol's own history, which the
    #: ranked table cannot redo from a snapshot — so it is carried here and
    #: persisted with the row.
    expected_move: dict[str, Any] | None = None

    def lift(self, horizon: int) -> float | None:
        """Probability divided by the base rate — the number that means something.

        A 12% chance is meaningless in isolation; 12% against a 3% base rate is
        a 4× lift and is the only honest way to present it.
        """
        prediction = self.probabilities.get(horizon)
        base = self.base_rates.get(horizon)
        if prediction is None or not base:
            return None
        return prediction.probability / base

    @property
    def extrapolated(self) -> bool:
        """True when any deployed head had to clamp an out-of-range feature."""
        return any(p.extrapolated for p in self.probabilities.values())

    @property
    def effective_band(self) -> str:
        """The band the row should display.

        When a calibrated probability exists it, not the heuristic score, is the
        validated statement — so the band follows the lift. Leaving the
        heuristic band in place produced rows reading "quiet" beside a 43%
        probability, which is two numbers on one line contradicting each other
        about the same thing.

        Thresholds are anchored on the F4 gate (top-decile lift >= 2.0 was the
        pre-registered bar for "meaningful"), not invented after the fact.
        """
        lift = self.lift(24)
        if lift is None:
            return self.read.band
        if lift >= 4.0:
            return "extreme"
        if lift >= 2.0:
            return "elevated"
        if lift >= 1.2:
            return "building"
        return "quiet"


async def score_symbol(
    executor: AsyncExecutor,
    *,
    symbol: str,
    exchange: str,
    liquidation_exchange: str,
    direction: Direction,
    now: datetime,
    model: SqueezeModel | None,
) -> ScoredSymbol:
    """Read every feed for one symbol and produce its decomposed score.

    Raises :class:`SqueezeComputationError` when the symbol has too little
    history to say anything — the caller maps that to 422 (detail view) or skips
    the symbol (background sweep).
    """
    since, until = repository.default_window(now, hours=LOOKBACK_HOURS)

    query = build_query(
        symbol=symbol,
        exchange=exchange,
        interval=CANDLE_INTERVAL,
        from_time=since,
        to_time=until,
        limit=LOOKBACK_HOURS,
    )
    page = await fetch_candles(executor, query, now=now)
    candles: list[CandleRow] = list(page.candles)
    if not candles:
        raise SqueezeComputationError(f"no {CANDLE_INTERVAL} candles for {symbol} on {exchange}")

    oi_points = await repository.fetch_open_interest(
        executor, symbol=symbol, exchange=exchange, since=since, until=until
    )
    funding = await repository.fetch_funding(executor, symbol=symbol, exchange=exchange, since=since, until=until)
    liquidations = await repository.fetch_liquidation_totals(
        executor,
        symbol=symbol,
        exchange=liquidation_exchange,
        since=now - timedelta(hours=LIQUIDATION_WINDOW_HOURS),
    )

    read = compute_squeeze_read(candles, oi_points, funding, liquidations, direction=direction)

    probabilities: dict[int, Prediction] = {}
    base_rates: dict[int, float | None] = {}
    if model is not None:
        probabilities = model.probabilities(read.features, direction=direction)
        base_rates = {h: model.base_rate(direction=direction, horizon=h) for h in HORIZONS}

    return ScoredSymbol(
        symbol=symbol,
        exchange=exchange,
        read=read,
        probabilities=probabilities,
        base_rates=base_rates,
        model_version=model.version if model is not None else None,
        calibrated=bool(probabilities),
        computed_at=now,
    )


def tape_payload(tape: Tape) -> dict[str, Any]:
    """Serialise the measured tape once, for both the snapshot and the API.

    One function rather than two literals: the ranked table reads this out of
    persisted evidence and the detail drawer reads it off a fresh computation,
    and a field present in one but not the other would show up as a column that
    mysteriously empties when a row is opened.
    """
    return {
        "status": tape.status,
        "excursion_pct": tape.excursion_pct,
        "retained_pct": tape.retained_pct,
        "threshold_pct": tape.threshold_pct,
        "progress": tape.progress,
        "volume_ratio": tape.volume_ratio,
        "volume_z": None if tape.volume_z is None else round(tape.volume_z, 4),
        "anchor_bars": tape.anchor_bars,
        # Prices, not percentages: the level plan is anchored on these, and the
        # ranked table rebuilds it from the persisted evidence blob.
        "anchor_price": tape.anchor_price,
        "invalidation_price": tape.invalidation_price,
    }


def to_snapshot_row(scored: ScoredSymbol) -> dict[str, Any]:
    """Flatten a scored symbol into a ``squeeze_scores`` insert row."""
    import json

    return {
        "ts": scored.computed_at.replace(minute=0, second=0, microsecond=0),
        "exchange": scored.exchange,
        "symbol": scored.symbol,
        "direction": scored.read.direction,
        "score": scored.read.score,
        "band": scored.effective_band,
        "p_squeeze_24h": (p24.probability if (p24 := scored.probabilities.get(24)) else None),
        "p_squeeze_72h": (p72.probability if (p72 := scored.probabilities.get(72)) else None),
        "model_version": scored.model_version,
        "calibrated": scored.calibrated,
        "evidence": json.dumps(
            {
                "components": [{"key": c.key, "value": c.rounded, "note": c.note} for c in scored.read.components],
                "features": {k: v for k, v in scored.read.features.items() if v is not None},
                "fuel": {
                    "assumption_based": scored.read.fuel.assumption_based,
                    "unit": scored.read.fuel.unit,
                    "bands_pct": list(scored.read.fuel.bands_pct),
                    "notional_usd": [round(v, 2) for v in scored.read.fuel.notional_usd],
                },
                "tape": tape_payload(scored.read.tape),
                "notes": list(scored.read.notes),
                "last_close": scored.read.last_close,
                "heuristic_band": scored.read.band,
                "extrapolated": scored.extrapolated,
                "clamped_features": sorted({f for p in scored.probabilities.values() for f in p.clamped_features}),
            }
        ),
    }
