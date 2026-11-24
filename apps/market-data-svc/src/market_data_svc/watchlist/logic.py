"""Pure watchlist computations — no I/O, fully unit-testable.

All prices are floats at this layer (converted from NUMERIC at the
repository boundary, same convention as candle_query). Percentages are
relative to the immutable entry price:

    current_change_pct = (last_price  - entry_price) / entry_price * 100
    max_gain_pct       = (highest     - entry_price) / entry_price * 100
    max_drawdown_pct   = (lowest      - entry_price) / entry_price * 100
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from platform_models import SymbolFormatError
from platform_models import normalize_symbol as normalize_venue_symbol
from platform_models.symbols import PAIR_SYMBOL_PATTERN as _PAIR_SYMBOL_PATTERN

#: Platform symbol shape, e.g. BTC-USDT (uppercase-normalized before matching).
SYMBOL_PATTERN = _PAIR_SYMBOL_PATTERN


class WatchlistValidationError(ValueError):
    """Invalid watchlist input (maps to HTTP 422)."""


def normalize_symbol(symbol: str, *, exchange: str = "") -> str:
    """Uppercase-trim a symbol and enforce the venue's symbol shape.

    The shape lives in ``platform_models.symbols`` so every boundary shares
    it; this wrapper only re-tags the failure as a watchlist error.
    """
    try:
        return normalize_venue_symbol(symbol, exchange=exchange)
    except SymbolFormatError as exc:
        raise WatchlistValidationError(str(exc)) from exc


def track_interval_for(exchange: str, default_interval: str) -> str:
    """Tracking interval for a venue (every venue tracks the configured default)."""
    del exchange
    return default_interval


def track_interval_candidates(exchange: str, default_interval: str) -> tuple[str, ...]:
    """Intervals to try, finest first, when adding a pair to the watchlist.

    The finest interval is preferred because a watchlist row is read as "what
    is it doing now". But the Squeeze Radar tracks ~120 perps whose only stored
    history is hourly — the derivatives ingester writes 1h candles for the whole
    scan universe, while the live 1m poller covers roughly ten symbols. Pinning
    to 1m therefore made every interesting mid-cap unwatchable, which is the
    opposite of useful: those are precisely the ones an operator wants to keep
    an eye on after the scanner surfaces them.

    Falling back is honest rather than lossy: the entry records which interval
    it was created with (``entry_price_source``), and refresh reads it back, so
    an hourly row updates hourly and says so instead of pretending to be live.
    """
    preferred = track_interval_for(exchange, default_interval)
    ladder = (preferred, "5m", "1h")
    return tuple(dict.fromkeys(ladder))


def interval_of_source(entry_price_source: str, *, fallback: str) -> str:
    """Recover the tracking interval an entry was created with.

    ``entry_price_source`` is stored as ``candle_<interval>``. Reading it back
    keeps a row on the interval it was added with, so a 1h-tracked pair does not
    silently start querying 1m data it does not have (and stop updating).
    """
    prefix = "candle_"
    if entry_price_source.startswith(prefix):
        interval = entry_price_source[len(prefix) :]
        if interval:
            return interval
    return fallback


def freshness_floor(exchange: str, now: datetime, max_age: timedelta) -> datetime:
    """Latest-candle acceptance floor. Crypto trades 24/7, so it is ``now - max_age``."""
    del exchange
    return now - max_age


def normalize_exchange(exchange: str) -> str:
    normalized = exchange.strip().lower()
    if not normalized:
        raise WatchlistValidationError("exchange must not be blank")
    return normalized


def pct_change(price: float, entry_price: float) -> float:
    """Percent change of ``price`` relative to ``entry_price``."""
    return (price - entry_price) / entry_price * 100.0


@dataclass(frozen=True)
class PriceWindow:
    """Aggregate of candles newer than an entry's cursor.

    ``high``/``low`` are the extremes across the window; ``last_close`` is
    the most recent close; ``last_open_time`` becomes the new cursor and
    ``last_close_time`` the new observation timestamp.
    """

    high: float
    low: float
    last_close: float
    last_open_time: datetime
    last_close_time: datetime


@dataclass(frozen=True)
class TrackingState:
    """The mutable-over-time slice of a watchlist entry (entry_price is fixed)."""

    entry_price: float
    last_price: float
    last_price_at: datetime
    last_candle_open_time: datetime
    highest_price: float
    lowest_price: float

    @property
    def current_change_pct(self) -> float:
        return pct_change(self.last_price, self.entry_price)

    @property
    def max_gain_pct(self) -> float:
        return pct_change(self.highest_price, self.entry_price)

    @property
    def max_drawdown_pct(self) -> float:
        return pct_change(self.lowest_price, self.entry_price)


def initial_state(*, entry_price: float, entry_time: datetime, entry_candle_open_time: datetime) -> TrackingState:
    """State at add time: extremes start at the entry price itself."""
    return TrackingState(
        entry_price=entry_price,
        last_price=entry_price,
        last_price_at=entry_time,
        last_candle_open_time=entry_candle_open_time,
        highest_price=entry_price,
        lowest_price=entry_price,
    )


def advance(state: TrackingState, window: PriceWindow | None) -> TrackingState:
    """Fold a candle window into the tracking state (immutably).

    ``None`` window (no candles newer than the cursor) returns the state
    unchanged — callers can use identity to skip the DB write.
    """
    if window is None:
        return state
    return TrackingState(
        entry_price=state.entry_price,
        last_price=window.last_close,
        last_price_at=window.last_close_time,
        last_candle_open_time=window.last_open_time,
        highest_price=max(state.highest_price, window.high),
        lowest_price=min(state.lowest_price, window.low),
    )
