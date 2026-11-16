"""Versioned watchlist API for the dashboard.

``POST /api/v1/watchlist``                  — add a pair (idempotent per owner+pair)
``GET /api/v1/watchlist``                   — list entries with computed stats
``POST /api/v1/watchlist/{id}/refresh``     — refresh one entry on demand
``DELETE /api/v1/watchlist/{id}``           — remove an entry

Updates ride on reads: list/refresh advance each entry from candles newer
than its persisted cursor (``last_candle_open_time``) in one bounded query
per entry, then persist only when new candles exist. No polling loop, no
exchange calls, no events — observation only.
"""

from __future__ import annotations

import dataclasses
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from market_data_svc.candle_query import AsyncExecutor
from market_data_svc.config import MarketDataSettings
from market_data_svc.watchlist import repository
from market_data_svc.watchlist.logic import (
    TrackingState,
    WatchlistValidationError,
    advance,
    freshness_floor,
    initial_state,
    interval_of_source,
    normalize_exchange,
    normalize_symbol,
    track_interval_candidates,
    track_interval_for,
)
from market_data_svc.watchlist.repository import WatchlistRecord
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/watchlist", tags=["watchlist"])

_settings: MarketDataSettings | None = None


def init_watchlist_routes(settings: MarketDataSettings) -> None:
    """Wire route configuration. Called once at app creation."""
    global _settings  # noqa: PLW0603
    _settings = settings


def _get_settings() -> MarketDataSettings:
    global _settings  # noqa: PLW0603
    if _settings is None:
        _settings = MarketDataSettings()
    return _settings


class AddWatchlistRequest(BaseModel):
    """Add a pair to the watchlist."""

    symbol: str = Field(min_length=3, max_length=32, description="Platform symbol, e.g. BTC-USDT")
    exchange: str = Field(default="binance", max_length=32, description="Candle feed (binance, binance_spot)")
    owner: str = Field(default="operator", min_length=1, max_length=64)
    note: str | None = Field(default=None, max_length=500, description="Optional free-text comment")


class UpdateNoteRequest(BaseModel):
    """Set or clear an entry's free-text note."""

    note: str | None = Field(default=None, max_length=500)


def _entry_payload(record: WatchlistRecord, state: TrackingState) -> dict[str, Any]:
    return {
        "entry_id": record.entry_id,
        "owner": record.owner,
        "symbol": record.symbol,
        "exchange": record.exchange,
        "added_at": record.added_at.isoformat(),
        "entry_price": record.entry_price,
        "entry_price_source": record.entry_price_source,
        "last_price": state.last_price,
        "last_price_at": state.last_price_at.isoformat(),
        "current_change_pct": state.current_change_pct,
        "highest_price_since_added": state.highest_price,
        "lowest_price_since_added": state.lowest_price,
        "max_gain_pct": state.max_gain_pct,
        "max_drawdown_pct": state.max_drawdown_pct,
        "updated_at": record.updated_at.isoformat(),
        "note": record.note,
    }


def _normalize_pair(symbol: str, exchange: str) -> tuple[str, str]:
    try:
        normalized_exchange = normalize_exchange(exchange)
        return normalize_symbol(symbol, exchange=normalized_exchange), normalized_exchange
    except WatchlistValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


async def _refresh_entry(session: AsyncExecutor, record: WatchlistRecord, *, interval: str) -> WatchlistRecord:
    """Advance one entry from candles past its cursor; persist only on change."""
    window = await repository.fetch_price_window(
        session,
        exchange=record.exchange,
        symbol=record.symbol,
        interval=interval,
        after_open_time=record.state.last_candle_open_time,
    )
    new_state = advance(record.state, window)
    if new_state is record.state:
        return record
    now = get_clock().now()
    await repository.update_tracking(session, entry_id=record.entry_id, state=new_state, now=now)
    return dataclasses.replace(record, state=new_state, updated_at=now)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Add a pair to the watchlist",
    description=(
        "Captures the freshest stored candle close as the immutable entry "
        "price. Re-adding an existing (owner, exchange, symbol) is idempotent: "
        "the existing entry is returned with 200 and its entry price untouched."
    ),
)
async def add_entry(body: AddWatchlistRequest, response: Response) -> dict[str, Any]:
    settings = _get_settings()
    symbol, exchange = _normalize_pair(body.symbol, body.exchange)
    clock = get_clock()
    now = clock.now()

    try:
        async with get_session() as session:
            existing = await repository.get_entry_by_pair(session, owner=body.owner, exchange=exchange, symbol=symbol)
            if existing is not None:
                response.status_code = status.HTTP_200_OK
                return {"created": False, "entry": _entry_payload(existing, existing.state)}

            if await repository.count_entries(session, owner=body.owner) >= settings.watchlist_max_entries:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"watchlist full ({settings.watchlist_max_entries} entries max)",
                )

            # Session-aware floor: an equity added on the weekend accepts
            # Friday's last bar; crypto keeps the plain wall-clock window.
            not_before = freshness_floor(exchange, now, settings.watchlist_max_price_age)
            # Try the finest interval first and fall back — the scan universe's
            # only stored history is hourly, and pinning to 1m made every
            # mid-cap the radar surfaces unwatchable.
            candidates = track_interval_candidates(exchange, settings.watchlist_track_interval)
            track_interval = candidates[0]
            latest = None
            for candidate in candidates:
                latest = await repository.fetch_latest_candle(
                    session,
                    exchange=exchange,
                    symbol=symbol,
                    interval=candidate,
                    not_before=not_before,
                )
                if latest is not None:
                    track_interval = candidate
                    break
            if latest is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=(
                        f"no price data ({'/'.join(candidates)}) for {symbol} on {exchange} "
                        f"within the last {settings.watchlist_max_price_age_hours:g}h of tradable time — "
                        "pair not supported or ingestion stale"
                    ),
                )

            state = initial_state(
                entry_price=latest.close,
                entry_time=latest.close_time,
                entry_candle_open_time=latest.open_time,
            )
            record = await repository.insert_entry(
                session,
                owner=body.owner,
                symbol=symbol,
                exchange=exchange,
                added_at=now,
                entry_price_source=f"candle_{track_interval}",
                state=state,
                now=now,
                note=body.note,
            )
            if record is None:
                # Lost an insert race — behave like the idempotent path.
                record = await repository.get_entry_by_pair(session, owner=body.owner, exchange=exchange, symbol=symbol)
                if record is None:  # pragma: no cover — conflict row vanished mid-transaction
                    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="concurrent watchlist change")
                response.status_code = status.HTTP_200_OK
                return {"created": False, "entry": _entry_payload(record, record.state)}
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"Database unavailable: {exc}"
        ) from exc

    logger.info(
        "watchlist_entry_added",
        symbol=symbol,
        exchange=exchange,
        owner=body.owner,
        entry_price=record.entry_price,
    )
    return {"created": True, "entry": _entry_payload(record, record.state)}


@router.get(
    "",
    summary="List watchlist entries with computed performance",
    description=(
        "Returns all entries for the owner with entry price, last price, "
        "current change %, extremes since added, and max gain/drawdown % "
        "precomputed. With refresh=true (default) each entry is first "
        "advanced from candles newer than its cursor."
    ),
)
async def list_entries(
    owner: str = Query(default="operator", min_length=1, max_length=64),
    refresh: bool = Query(default=True, description="Advance entries from stored candles before returning"),
) -> dict[str, Any]:
    settings = _get_settings()
    try:
        async with get_session() as session:
            records = await repository.list_entries(session, owner=owner)
            entries = []
            for record in records:
                if refresh:
                    record = await _refresh_entry(
                        session,
                        record,
                        interval=interval_of_source(
                            record.entry_price_source,
                            fallback=track_interval_for(record.exchange, settings.watchlist_track_interval),
                        ),
                    )
                entries.append(_entry_payload(record, record.state))
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"Database unavailable: {exc}"
        ) from exc

    return {"generated_at": get_clock().now().isoformat(), "owner": owner, "count": len(entries), "entries": entries}


@router.post(
    "/{entry_id}/refresh",
    summary="Refresh one watchlist entry on demand",
)
async def refresh_entry(entry_id: UUID) -> dict[str, Any]:
    settings = _get_settings()
    try:
        async with get_session() as session:
            record = await repository.get_entry(session, entry_id=str(entry_id))
            if record is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="watchlist entry not found")
            record = await _refresh_entry(
                session,
                record,
                interval=interval_of_source(
                    record.entry_price_source,
                    fallback=track_interval_for(record.exchange, settings.watchlist_track_interval),
                ),
            )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"Database unavailable: {exc}"
        ) from exc

    return {"entry": _entry_payload(record, record.state)}


@router.patch(
    "/{entry_id}",
    summary="Update a watchlist entry's note",
)
async def update_note(entry_id: UUID, body: UpdateNoteRequest) -> dict[str, Any]:
    now = get_clock().now()
    note = body.note.strip() if body.note and body.note.strip() else None
    try:
        async with get_session() as session:
            record = await repository.update_note(session, entry_id=str(entry_id), note=note, now=now)
            if record is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="watchlist entry not found")
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"Database unavailable: {exc}"
        ) from exc

    return {"entry": _entry_payload(record, record.state)}


@router.delete(
    "/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a watchlist entry",
)
async def remove_entry(entry_id: UUID) -> Response:
    try:
        async with get_session() as session:
            deleted = await repository.delete_entry(session, entry_id=str(entry_id))
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"Database unavailable: {exc}"
        ) from exc

    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="watchlist entry not found")
    logger.info("watchlist_entry_removed", entry_id=str(entry_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
