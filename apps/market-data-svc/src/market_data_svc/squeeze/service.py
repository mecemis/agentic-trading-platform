"""Composition of repository reads + pure scoring into one symbol's read.

Kept separate from ``routes`` so the background scorer and the HTTP detail
endpoint share exactly one code path. If they diverged, the ranked table and the
detail drawer could disagree about the same symbol at the same instant — the
kind of inconsistency that destroys trust in a surface whose only job is to be
believed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any

from market_data_svc.candle_query import AsyncExecutor, CandleRow, build_query, fetch_candles
from market_data_svc.equity_sectors import repository as equity_sector_repository
from market_data_svc.equity_short import repository as equity_repository
from market_data_svc.squeeze import repository
from market_data_svc.squeeze.equity_logic import (
    ShortInterestSnapshot,
    ShortVolumePoint,
    compute_equity_squeeze_read,
)
from market_data_svc.squeeze.equity_magnitude import measured_move_payload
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
#: Equities are scored on daily bars: the evidence underneath is semi-monthly
#: short interest and daily short volume, so an hourly grid would add rows
#: without adding evidence.
EQUITY_CANDLE_INTERVAL = "1d"
#: And on the SPLIT-adjusted series, not the raw candles the trading path keeps.
#:
#: Everything this read measures is a price excursion: ATR, realised vol, the
#: distance to the 250-session high, the tape, and the conditional move size
#: over ~900 sessions. On raw bars a 4:1 split is a -75% single-day print, which
#: inflates ATR, fabricates events and can mark the tape "fired" on arithmetic.
#:
#: Split-adjusted rather than total-return, though, and the difference is not
#: pedantry: a dividend gap is a real print — the short owes the dividend, a
#: stop sees the drop — so adjusting it away would understate exactly the
#: downside excursions this scan exists to measure, and would pull every
#: high-yielder artificially close to its own 250-session high. On the current
#: universe the two bases differ by more than 5 points of annual return on 9 of
#: 81 names, all of them BDCs and REITs.
EQUITY_PRICE_BASIS = "split"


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


#: Equity horizons in SESSIONS, keyed by the same hour labels the crypto scan
#: uses. 24h is the next session and 72h is three — the labels are kept
#: identical so one client renders both scans, and ``HORIZONS_DOC`` on the
#: equity side spells the mapping out rather than leaving it implied.
EQUITY_HORIZON_BARS: dict[int, int] = {24: 1, 72: 3}
#: Daily bars pulled for an equity read: enough for the measured conditional
#: move (which needs a few hundred observations) plus the trailing statistics.
#: The adjusted series must be hydrated at least this deep — see
#: ``equity_sectors_history_days``, which is kept in step with it. Asking for
#: more than is stored does not fail, it just quietly measures on less.
EQUITY_LOOKBACK_DAYS = 900
#: Reg SHO sessions read for the flow block, in calendar days.
EQUITY_SHORT_VOLUME_DAYS = 45


def _adjusted_row_to_candle(row: dict[str, Any]) -> CandleRow:
    """Map an adjusted daily bar onto the shape the pure scoring core reads.

    ``quote_volume`` is derived rather than stored: the adjusted series keeps
    share volume, and the equity read only ever wants a dollar figure as a
    liquidity proxy. ``trade_count`` has no equity analogue and is left at zero
    rather than invented.
    """
    close = float(row["close"])
    volume = float(row["volume"] or 0)
    return CandleRow(
        open_time=datetime.combine(row["trade_date"], time.min, tzinfo=UTC),
        open=float(row["open"]),
        high=float(row["high"]),
        low=float(row["low"]),
        close=close,
        volume=volume,
        quote_volume=close * volume,
        trade_count=0,
    )


async def score_equity_symbol(
    executor: AsyncExecutor,
    *,
    symbol: str,
    exchange: str,
    direction: Direction,
    now: datetime,
) -> ScoredSymbol:
    """Read one US equity's price history and both FINRA feeds into a score.

    Deliberately has no ``model`` parameter. The calibrated artifact was fitted
    on crypto perpetual features — open interest, funding, liquidation fuel —
    none of which exist here, and applying it to a different feature vector
    would produce a confident number about nothing. Equity rows are always
    ``calibrated: false``.
    """
    since, _ = repository.default_window(now, hours=24 * EQUITY_LOOKBACK_DAYS)
    rows = await equity_sector_repository.fetch_ohlcv(
        executor, symbol=symbol, since=since.date(), adjustment=EQUITY_PRICE_BASIS
    )
    candles = [_adjusted_row_to_candle(row) for row in rows]
    if not candles:
        # Named precisely: this is a hydration gap in the adjusted series, not a
        # symbol without history. Falling back to the raw candles would silently
        # mix two price bases inside one scan, which is worse than a skipped row.
        raise SqueezeComputationError(f"no {EQUITY_PRICE_BASIS}-adjusted daily bars for {symbol} on {exchange}")

    history = await equity_repository.fetch_short_interest_history(executor, symbol=symbol)
    snapshot = None
    if history:
        newest = history[0]
        previous = history[1] if len(history) > 1 else None
        # FINRA's own ``previousShortPositionQuantity`` is preferred; the stored
        # prior settlement is the fallback for rows that predate it.
        previous_qty = newest.get("previous_short_qty")
        if previous_qty is None and previous is not None:
            previous_qty = previous.get("short_qty")
        snapshot = ShortInterestSnapshot(
            settlement_date=newest["settlement_date"],
            short_qty=int(newest["short_qty"]),
            previous_short_qty=int(previous_qty) if previous_qty is not None else None,
            avg_daily_volume=int(newest["avg_daily_volume"]) if newest.get("avg_daily_volume") else None,
            days_to_cover=float(newest["days_to_cover"]) if newest.get("days_to_cover") is not None else None,
            change_pct=float(newest["change_pct"]) if newest.get("change_pct") is not None else None,
        )

    volume_rows = await equity_repository.fetch_short_volume_window(
        executor, symbol=symbol, since=(now - timedelta(days=EQUITY_SHORT_VOLUME_DAYS)).date()
    )
    short_volume = [
        ShortVolumePoint(
            trade_date=row["trade_date"],
            short_volume=int(row["short_volume"]),
            short_exempt_volume=int(row["short_exempt_volume"] or 0),
            total_volume=int(row["total_volume"]),
        )
        for row in volume_rows
    ]

    read = compute_equity_squeeze_read(candles, snapshot, short_volume, direction=direction, now=now)

    expected_move: dict[str, Any] = {}
    for horizon, bars in EQUITY_HORIZON_BARS.items():
        payload = measured_move_payload(
            candles, direction=direction, atr_pct=read.features.get("atr_pct"), horizon_bars=bars
        )
        if payload is not None:
            expected_move[str(horizon)] = payload

    return ScoredSymbol(
        symbol=symbol,
        exchange=exchange,
        read=read,
        probabilities={},
        base_rates={},
        model_version=None,
        calibrated=False,
        computed_at=now,
        expected_move=expected_move,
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
                # Persisted only where it was MEASURED (equities). The crypto
                # cell is a pure function of atr_pct, so storing it would create
                # a second copy to drift out of step with the constants.
                **({"expected_move": scored.expected_move} if scored.expected_move else {}),
                "tape": tape_payload(scored.read.tape),
                "notes": list(scored.read.notes),
                "last_close": scored.read.last_close,
                "heuristic_band": scored.read.band,
                "extrapolated": scored.extrapolated,
                "clamped_features": sorted({f for p in scored.probabilities.values() for f in p.clamped_features}),
            }
        ),
    }
