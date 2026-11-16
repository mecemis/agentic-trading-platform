"""HTTP shell for the squeeze surface. Thin: validate, read, envelope, log.

Two endpoints with deliberately different mechanics:

* ``GET /api/v1/squeeze`` reads the ranked table from persisted snapshots. It
  must be fast over ~120 symbols and it must show what was actually forecast at
  snapshot time, not a re-derivation.
* ``GET /api/v1/squeeze/{symbol}`` computes on read, like ``levels``. The detail
  drawer is per-symbol and on demand, so freshness beats caching there.

Every response carries ``calibrated`` and, when calibrated, the base rate and
lift beside each probability. A probability shown without its base rate invites
the reader to supply their own prior, which is the failure mode this whole
surface is trying to avoid.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from market_data_svc.candle_query import CandleQueryError
from market_data_svc.config import MarketDataSettings
from market_data_svc.squeeze import repository, service
from market_data_svc.squeeze.equity_logic import HORIZONS_DOC as EQUITY_HORIZONS_DOC
from market_data_svc.squeeze.levels import PLAN_HORIZON_HOURS, plan_from_evidence, plan_payload
from market_data_svc.squeeze.logic import HORIZONS_DOC, SqueezeComputationError
from market_data_svc.squeeze.magnitude import expected_move_payload
from market_data_svc.squeeze.model import HORIZONS, SqueezeModel, load_model
from platform_config import get_clock
from platform_config.database import get_session
from platform_models.symbols import SymbolFormatError, is_equity_venue, normalize_symbol
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/squeeze", tags=["squeeze"])

DEFAULT_LIMIT = 50
MAX_LIMIT = 250
#: Snapshots older than this are not shown — a stale ranking presented as
#: current is worse than an empty table.
SNAPSHOT_MAX_AGE_HOURS = 6
#: The equity market is closed most of the week. A snapshot taken at Friday's
#: close is the current state of the scan on Sunday, so the cut has to clear a
#: weekend plus a long holiday break rather than six hours.
EQUITY_SNAPSHOT_MAX_AGE_HOURS = 96

_settings: MarketDataSettings | None = None
_model: SqueezeModel | None = None


def init_squeeze_routes(settings: MarketDataSettings, *, model: SqueezeModel | None = None) -> None:
    """Bind settings (and optionally a preloaded model) for the request path."""
    global _settings, _model
    _settings = settings
    _model = model if model is not None else load_model()


def _require_settings() -> MarketDataSettings:
    if _settings is None:
        raise HTTPException(status_code=503, detail="squeeze routes are not initialised")
    return _settings


def _probability_block(scored: service.ScoredSymbol) -> dict[str, Any]:
    """Probabilities always travel with their base rate and lift, or not at all."""
    if not scored.calibrated:
        return {
            "calibrated": False,
            "model_version": None,
            "horizons": {},
            "disclaimer": (
                "No calibrated model is deployed. The score orders symbols by evidence weight; "
                "it is not a probability and must not be read as one."
            ),
        }
    horizons: dict[str, Any] = {}
    for horizon in HORIZONS:
        if horizon not in scored.probabilities:
            continue
        lift = scored.lift(horizon)
        prediction = scored.probabilities[horizon]
        horizons[str(horizon)] = {
            "probability": round(prediction.probability, 5),
            "base_rate": scored.base_rates.get(horizon),
            "lift": None if lift is None else round(lift, 2),
            "extrapolated": prediction.extrapolated,
            "clamped_features": list(prediction.clamped_features),
        }
    block: dict[str, Any] = {
        "calibrated": True,
        "model_version": scored.model_version,
        "horizons": horizons,
    }
    if scored.extrapolated:
        # The model was fitted on 7 majors and is applied to ~120 symbols. A
        # thin listing whose volatility sits past anything the fit ever saw gets
        # its inputs clamped to the training range, and the reader is told —
        # the walk-forward validation does not extend to inputs the fit never
        # covered, and presenting the number without that caveat would imply it
        # does.
        block["extrapolated"] = True
        block["extrapolation_note"] = (
            "Some inputs fell outside the range the model was fitted on and were clamped. "
            "Treat this probability as indicative only — the walk-forward validation does not "
            "cover inputs this far from the training set."
        )
    return block


def _reject_equity_long(exchange: str, direction: str) -> None:
    """Equities have no long-crowding feed, so the long read is refused.

    Refused rather than mirrored: the short logic reads short interest and Reg
    SHO short volume, and there is no published per-symbol equivalent for the
    long side. Flipping the signs would produce a confident-looking read over
    data that does not exist, which is worse than an unavailable tab.
    """
    if is_equity_venue(exchange) and direction == "long":
        raise HTTPException(
            status_code=422,
            detail=(
                "the long-flush read is not available for equities: no per-symbol feed measures "
                "long crowding (there is no open interest or margin balance to read)"
            ),
        )


def _expected_move_block(atr_pct: float | None, direction: str) -> dict[str, Any]:
    """Conditional move size per horizon, derived from the symbol's own ATR.

    Read off the snapshot's own feature vector rather than stored alongside it:
    it is a pure function of ``atr_pct`` and two measured constants, so
    persisting it would create a second copy to drift and a migration to carry.
    """
    out: dict[str, Any] = {}
    for horizon in HORIZONS:
        payload = expected_move_payload(
            atr_pct=atr_pct,
            direction=direction,  # type: ignore[arg-type]
            horizon=horizon,
        )
        if payload is not None:
            out[str(horizon)] = payload
    return out


def _row_expected_move(row: dict[str, Any], direction: str) -> dict[str, Any]:
    """The row's conditional-move cells, whichever side measured them.

    Equities MEASURE the distribution per symbol at scoring time and carry it in
    the snapshot; crypto derives it from ``atr_pct``, which is a pure function
    and needs no storage.
    """
    evidence = row["evidence"] or {}
    stored = evidence.get("expected_move")
    if stored:
        return dict(stored)
    return _expected_move_block((evidence.get("features") or {}).get("atr_pct"), direction)


def _ranked_row(row: dict[str, Any], direction: str) -> dict[str, Any]:
    """One ranked-table row, snapshot fields plus the two derived blocks."""
    moves = _row_expected_move(row, direction)
    return {
        "symbol": row["symbol"],
        "score": row["score"],
        "band": row["band"],
        "calibrated": row["calibrated"],
        "model_version": row["model_version"],
        "p_squeeze_24h": row["p_squeeze_24h"],
        "p_squeeze_72h": row["p_squeeze_72h"],
        "extrapolated": bool((row["evidence"] or {}).get("extrapolated")),
        "snapshot_at": row["ts"].isoformat(),
        "evidence": row["evidence"],
        "expected_move": moves,
        # Entry / stop / targets as PRICES, rebuilt from the same snapshot the
        # row is rendered from. Derived here rather than persisted for the same
        # reason ``expected_move`` is: it is a pure function of numbers already
        # in the blob, and a second stored copy is a second thing to drift.
        "plan": plan_from_evidence(
            row["evidence"],
            direction=direction,  # type: ignore[arg-type]
            move=moves.get(str(PLAN_HORIZON_HOURS)),
        ),
    }


@router.get("", summary="Ranked squeeze candidates across the tracked universe")
async def list_squeeze(
    direction: str = Query(default="short", description="short (squeeze) or long (flush)"),
    exchange: str = Query(default="binance", description="Venue the scores were computed for"),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
) -> dict[str, Any]:
    if direction not in ("short", "long"):
        raise HTTPException(status_code=422, detail="direction must be 'short' or 'long'")
    _reject_equity_long(exchange, direction)
    equity = is_equity_venue(exchange)

    clock = get_clock()
    started = clock.now()
    # Equity snapshots are written on the same hourly sweep but the market is
    # shut two thirds of the day and all weekend; a 6-hour cut would empty the
    # tab every Monday morning for a scan that is still perfectly current.
    max_age = EQUITY_SNAPSHOT_MAX_AGE_HOURS if equity else SNAPSHOT_MAX_AGE_HOURS
    since = started - timedelta(hours=max_age)
    try:
        async with get_session() as session:
            rows = await repository.fetch_latest_scores(session, exchange=exchange, direction=direction, since=since)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc

    # Base rates travel with the list so a client can never render a
    # probability without the prior it has to be read against. "4.3%" alone
    # invites the reader to supply their own; against a base rate of 8.4% it
    # correctly reads as LESS likely than usual — the opposite conclusion.
    # The calibrated artifact was fitted on crypto perpetual features. Showing
    # ITS base rates beside an equity row would invite exactly the comparison
    # this surface exists to prevent, so the equity scan reports none.
    base_rates = {
        str(horizon): (None if equity else (_model.base_rate(direction=direction, horizon=horizon) if _model else None))
        for horizon in HORIZONS
    }

    duration_ms = (clock.now() - started).total_seconds() * 1000
    logger.info("squeeze_ranked", direction=direction, rows=len(rows), duration_ms=round(duration_ms, 1))
    return {
        "direction": direction,
        "exchange": exchange,
        "generated_at": started.isoformat(),
        "snapshot_max_age_hours": max_age,
        "count": len(rows[:limit]),
        "horizons": EQUITY_HORIZONS_DOC if equity else HORIZONS_DOC,
        "base_rates": base_rates,
        "results": [_ranked_row(row, direction) for row in rows[:limit]],
    }


@router.get("/{symbol}", summary="Decomposed squeeze evidence for one symbol")
async def get_squeeze_detail(
    symbol: str,
    direction: str = Query(default="short", description="short (squeeze) or long (flush)"),
    exchange: str = Query(default="binance"),
) -> dict[str, Any]:
    settings = _require_settings()
    if direction not in ("short", "long"):
        raise HTTPException(status_code=422, detail="direction must be 'short' or 'long'")
    _reject_equity_long(exchange, direction)
    equity = is_equity_venue(exchange)
    try:
        normalized = normalize_symbol(symbol, exchange=exchange)
    except SymbolFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    clock = get_clock()
    started = clock.now()
    try:
        async with get_session() as session:
            if equity:
                scored = await service.score_equity_symbol(
                    session,
                    symbol=normalized,
                    exchange=exchange,
                    direction=direction,  # type: ignore[arg-type]
                    now=started,
                )
            else:
                scored = await service.score_symbol(
                    session,
                    symbol=normalized,
                    exchange=exchange,
                    liquidation_exchange=settings.liquidation_venue,
                    direction=direction,  # type: ignore[arg-type]
                    now=started,
                    model=_model,
                )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    except CandleQueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SqueezeComputationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    read = scored.read
    # Equities measure their conditional move per symbol; crypto derives it.
    expected = (
        scored.expected_move
        if scored.expected_move is not None
        else _expected_move_block(read.features.get("atr_pct"), direction)
    )
    duration_ms = (clock.now() - started).total_seconds() * 1000
    logger.info(
        "squeeze_computed",
        symbol=normalized,
        direction=direction,
        score=read.score,
        duration_ms=round(duration_ms, 1),
    )
    return {
        "symbol": normalized,
        "exchange": exchange,
        "direction": direction,
        "computed_at": started.isoformat(),
        "last_close": read.last_close,
        "score": read.score,
        # When a calibrated probability exists it, not the heuristic score, is
        # the validated statement, so the band follows the lift. Otherwise two
        # numbers on the same row contradict each other about the same thing —
        # "quiet" beside a 4.5x lift.
        "band": scored.effective_band,
        "heuristic_band": read.band,
        "probability": _probability_block(scored),
        "expected_move": expected,
        # Same four levels the ranked row shows, recomputed on the fresh read so
        # the drawer and the table can never quote different prices for one
        # symbol at one instant.
        "plan": plan_payload(
            last_close=read.last_close,
            atr_pct=read.features.get("atr_pct"),
            direction=direction,  # type: ignore[arg-type]
            move=expected.get(str(PLAN_HORIZON_HOURS)),
            trigger_price=read.features.get("trigger_price"),
            invalidation_price=read.tape.invalidation_price,
        ),
        # Measured, not forecast: how much of the qualifying move has already
        # happened. Sits beside the probability on purpose — "34% chance" reads
        # very differently next to "the move is 90% spent".
        "tape": service.tape_payload(read.tape),
        "components": [{"key": c.key, "value": c.rounded, "note": c.note} for c in read.components],
        "features": read.features,
        "fuel": {
            "assumption_based": read.fuel.assumption_based,
            "unit": read.fuel.unit,
            "bands_pct": list(read.fuel.bands_pct),
            "notional_usd": [round(v, 2) for v in read.fuel.notional_usd],
            "disclaimer": (
                # Two different claims, and conflating them would overstate one
                # and understate the other: the crypto ladder rests on an
                # unobservable leverage mix, the equity one is arithmetic on two
                # published numbers whose only weakness is their age.
                (
                    "Short interest that would have to be bought back, capped by how much volume "
                    "trades. Arithmetic on published figures, but the short-interest half is "
                    "semi-monthly and up to two weeks old."
                )
                if read.fuel.unit == "adv_days"
                else (
                    "Modelled from open-interest changes and an assumed leverage mix; "
                    "exchanges do not publish per-position leverage. Directional magnitude, not a measurement."
                )
            ),
        },
        "gaps": list(read.notes),
    }
