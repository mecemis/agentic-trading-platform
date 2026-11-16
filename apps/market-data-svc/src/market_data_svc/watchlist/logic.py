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

from platform_models import EQUITY_EXCHANGES, SESSION_EXCHANGES, SymbolFormatError, get_calendar
from platform_models import normalize_symbol as normalize_venue_symbol
from platform_models.symbols import EQUITY_SYMBOL_PATTERN as _EQUITY_SYMBOL_PATTERN
from platform_models.symbols import PAIR_SYMBOL_PATTERN as _PAIR_SYMBOL_PATTERN

#: Platform symbol shape, e.g. BTC-USDT (uppercase-normalized before matching).
SYMBOL_PATTERN = _PAIR_SYMBOL_PATTERN
#: Equity symbols are plain tickers (AAPL) — no quote leg (equities E2.6).
EQUITY_SYMBOL_PATTERN = _EQUITY_SYMBOL_PATTERN

#: Equities ingest no 1m candles; 1h is their finest stored interval.
EQUITY_TRACK_INTERVAL = "1h"
#: What an equity row falls back to when no hourly bar exists for it.
#:
#: Only the ~29 configured mega-caps are polled hourly. Everything the Squeeze
#: Radar and the sector board surface — the mid- and small-caps an operator
#: actually wants to keep an eye on after a scanner names them — has daily bars
#: and nothing finer, so pinning equities to 1h made precisely those unwatchable.
#: Exactly the failure the crypto ladder below was built to avoid, one venue over.
EQUITY_FALLBACK_INTERVAL = "1d"


class WatchlistValidationError(ValueError):
    """Invalid watchlist input (maps to HTTP 422)."""


def normalize_symbol(symbol: str, *, exchange: str = "") -> str:
    """Uppercase-trim a symbol and enforce the venue's symbol shape.

    Crypto venues use the platform BASE-QUOTE pair form (BTC-USDT);
    equity venues use plain tickers (AAPL). The shapes live in
    ``platform_models.symbols`` so every venue-aware boundary shares them;
    this wrapper only re-tags the failure as a watchlist error.
    """
    try:
        return normalize_venue_symbol(symbol, exchange=exchange)
    except SymbolFormatError as exc:
        raise WatchlistValidationError(str(exc)) from exc


#: Borsa Istanbul stores hourly bars for the recent window and daily closes for
#: the long history. There is no minute feed, so an hour is the finest a BIST
#: row can be.
#:
#: **Hourly is what the row is tracked on.** The daily series carries ONE point
#: per session and it only lands after 18:20 Istanbul, because until the market
#: settles the source's "close" is a live price rather than a close. Tracking a
#: row on that meant every BIST entry read +0.00% for the whole trading day
#: while the share was visibly moving, and only came alive after the market had
#: already shut — which is the opposite of what a watchlist is for.
BIST_TRACK_INTERVAL = "1h"
BIST_FALLBACK_INTERVAL = "1d"


def track_interval_for(exchange: str, default_interval: str) -> str:
    """Tracking interval for a venue: equities pin to their finest stored bar."""
    if exchange in EQUITY_EXCHANGES:
        return EQUITY_TRACK_INTERVAL
    if exchange in SESSION_EXCHANGES:
        return BIST_TRACK_INTERVAL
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
    ladder: tuple[str, ...]
    if exchange in EQUITY_EXCHANGES:
        ladder = (preferred, EQUITY_FALLBACK_INTERVAL)
    elif exchange in SESSION_EXCHANGES:
        # Hourly first, daily behind it. Daily used to lead here on the grounds
        # that the hourly mirror only covered a recent window and a long-listed
        # share might have no recent hours — but the mirror now carries every
        # one of the ~629 traded tickers with about two years of bars each, so
        # that premise no longer holds, while the cost of leading with daily
        # (a row frozen from the open until 18:20 Istanbul) is paid every
        # session. A ticker with no hourly history still falls through to daily
        # and stays watchable.
        ladder = (preferred, BIST_FALLBACK_INTERVAL)
    else:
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
    """Latest-candle acceptance floor, anchored to tradable time.

    Equity venues stop the clock at the session close, so a weekend add
    accepts Friday's last bar instead of demanding wall-clock-fresh data;
    24/7 venues degrade to ``now - max_age`` unchanged.
    """
    return get_calendar(exchange).previous_session_close(now) - max_age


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
