"""Venue-aware symbol shapes for the platform's HTTP boundaries.

Crypto venues use the platform BASE-QUOTE pair form (``BTC-USDT``); share
markets use plain tickers (``AAPL``, ``THYAO``). Every operator-facing endpoint
that takes a symbol must gate on the *venue's* shape — a crypto-only gate
silently locks a whole lane out of a feature (that is exactly how AI analysis,
bot plans, and bot creation stayed crypto-only after the equity lane shipped).

The question this module asks is "what SHAPE does this venue's symbols take",
which is not the same question as "when does it trade". Borsa Istanbul uses
plain tickers and does not trade NYSE hours; deciding the shape from
``EQUITY_EXCHANGES`` — which means the session — rejected every BIST ticker as a
malformed crypto pair, the same mistake one level down.

Pure string validation: no I/O, no clock, no universe lookup. A symbol that
matches the shape is well-formed, not necessarily tradable — the data layer
still decides whether it has candles.
"""

from __future__ import annotations

import re

from platform_models.market_calendar import EQUITY_EXCHANGES, SESSION_EXCHANGES

#: Platform crypto pair shape, e.g. BTC-USDT (uppercase-normalized first).
PAIR_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{1,20}-[A-Z0-9]{1,12}$")
#: Share tickers are plain, no quote leg: AAPL, V, GOOGL, THYAO.
EQUITY_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{1,10}$")

#: Venues whose symbols are plain tickers. A SHAPE question, deliberately
#: separate from the session sets it is built from: a venue can use tickers
#: without trading New York hours, and Borsa Istanbul does exactly that.
PLAIN_TICKER_EXCHANGES: frozenset[str] = EQUITY_EXCHANGES | SESSION_EXCHANGES

_PAIR_HINT = "expected BASE-QUOTE form like BTC-USDT"
_EQUITY_HINT = "expected a plain ticker like AAPL"


class SymbolFormatError(ValueError):
    """Symbol does not match its venue's shape (maps to HTTP 422)."""


def is_equity_venue(exchange: str) -> bool:
    """True when the venue's symbols are plain tickers rather than pairs.

    Named for the shape it decides, not for the session. Every share market
    qualifies — US venues and Borsa Istanbul alike — because the question here
    is what a symbol looks like, not when it trades.
    """
    return exchange.strip().lower() in PLAIN_TICKER_EXCHANGES


def normalize_symbol(symbol: str, *, exchange: str = "") -> str:
    """Uppercase-trim a symbol and enforce the venue's shape.

    An unknown or empty ``exchange`` is treated as a crypto venue, matching
    the platform default (``binance``) used by the request models.
    """
    normalized = symbol.strip().upper()
    if is_equity_venue(exchange):
        if not EQUITY_SYMBOL_PATTERN.match(normalized):
            raise SymbolFormatError(f"invalid equity symbol {symbol!r}; {_EQUITY_HINT}")
        return normalized
    if not PAIR_SYMBOL_PATTERN.match(normalized):
        raise SymbolFormatError(f"invalid symbol {symbol!r}; {_PAIR_HINT}")
    return normalized


def normalize_symbol_any_venue(symbol: str) -> str:
    """Uppercase-trim a symbol accepting either venue's shape.

    For venue-agnostic lookups and filters (e.g. "list bots for this symbol")
    where the caller has no exchange to disambiguate with.
    """
    normalized = symbol.strip().upper()
    if PAIR_SYMBOL_PATTERN.match(normalized) or EQUITY_SYMBOL_PATTERN.match(normalized):
        return normalized
    raise SymbolFormatError(f"invalid symbol {symbol!r}; {_PAIR_HINT} or {_EQUITY_HINT}")
