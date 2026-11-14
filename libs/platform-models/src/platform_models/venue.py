"""Canonical execution-venue identities.

A venue is **exchange family + market**: where an order actually fills.
``binance-global-perp`` and ``binance-global-spot`` are different venues; they
have different books, different balances, and different position semantics.

**Network is deliberately NOT part of the identity.** Testnet and mainnet are
two deployments of the same venue, so flipping ``use_testnet`` must not change
which venue an intent names — otherwise every strategy's venue would silently
become wrong the day real money is armed. Network lives on the runtime
descriptor (``live_execution_svc.venue.VenueDescriptor``), next to
``real_money``, which is where an operator needs to see it.

Pure string mapping: no I/O, no clock, no config. Unknown inputs raise —
guessing a venue is how an order ends up on the wrong exchange.
"""

from __future__ import annotations

from platform_models.symbols import EQUITY_SYMBOL_PATTERN

#: Binance Global USDⓈ-M perpetual futures. The platform's original venue:
#: everything executed here before venues were a concept.
VENUE_BINANCE_GLOBAL_PERP = "binance-global-perp"
#: Binance Global spot.
VENUE_BINANCE_GLOBAL_SPOT = "binance-global-spot"
#: Binance TR (Türkiye) spot — separate exchange, separate account, separate
#: symbol shape (``BTC_USDT``). No public testnet.
VENUE_BINANCE_TR_SPOT = "binance-tr-spot"
#: Bybit spot. Symbols are concatenated (``BTCUSDT``), like Binance Global.
#: LIVE ONLY — no sandbox is wired, so a Bybit venue is always real money.
VENUE_BYBIT_SPOT = "bybit-spot"
#: Bybit USDT linear perpetuals. Live only, same as spot.
VENUE_BYBIT_PERP = "bybit-perp"
#: OKX spot. Symbols are hyphenated (``BTC-USDT``) — the same shape the platform
#: uses internally, which is convenient but must still go through an explicit
#: mapping so the coincidence never becomes an assumption.
VENUE_OKX_SPOT = "okx-spot"
#: OKX USDT perpetual swaps (``BTC-USDT-SWAP``).
VENUE_OKX_PERP = "okx-perp"
#: Alpaca US equities (paper today; live deferred).
VENUE_ALPACA_EQUITY = "alpaca-equity"

KNOWN_VENUES: frozenset[str] = frozenset(
    {
        VENUE_BINANCE_GLOBAL_PERP,
        VENUE_BINANCE_GLOBAL_SPOT,
        VENUE_BINANCE_TR_SPOT,
        VENUE_BYBIT_SPOT,
        VENUE_BYBIT_PERP,
        VENUE_OKX_SPOT,
        VENUE_OKX_PERP,
        VENUE_ALPACA_EQUITY,
    }
)

#: Venues with no execution adapter yet. A venue can be *named* (so it appears in
#: config, the UI picker, and position keys) long before it can be *traded* —
#: keeping the two apart is what lets the identity land before the adapter.
#: ``venue_registry`` builds a MockExchangeAdapter for these, and the descriptor
#: reports ``network="mock"`` / ``real_money=False``, so the UI shows MOCK rather
#: than implying a real account.
#: Empty as of 2026-08-09: every named venue now has an adapter. Kept rather
#: than deleted, because the *separation* is the invariant — a new exchange
#: identity should land here first (config, UI picker, position keys) and only
#: leave once its adapter exists. Removing a venue from this set is the switch
#: that makes it tradeable.
VENUES_WITHOUT_ADAPTER: frozenset[str] = frozenset()

#: Venues whose symbols are plain equity tickers and whose sessions are gapped.
EQUITY_VENUES: frozenset[str] = frozenset({VENUE_ALPACA_EQUITY})

#: What an intent without an explicit venue historically meant. Producers use
#: it as their configured default so V1 is behaviour-neutral; it is NOT a
#: fallback for an unrecognized venue (see :func:`normalize_venue`).
LEGACY_CRYPTO_VENUE = VENUE_BINANCE_GLOBAL_PERP

#: Market-data exchange labels (``MarketMeta.series[].exchange``, the chart's
#: picker, a bot's ``exchange`` column) → execution venue. The label names a
#: candle series; the venue names a book. They coincide today only because one
#: venue executes everything — never treat them as the same string.
_EXCHANGE_LABEL_TO_VENUE: dict[str, str] = {
    "binance": VENUE_BINANCE_GLOBAL_PERP,
    "binance-testnet": VENUE_BINANCE_GLOBAL_PERP,
    "binance_spot": VENUE_BINANCE_GLOBAL_SPOT,
    "binance-spot": VENUE_BINANCE_GLOBAL_SPOT,
    "binance_tr": VENUE_BINANCE_TR_SPOT,
    "binance-tr": VENUE_BINANCE_TR_SPOT,
    "bybit": VENUE_BYBIT_PERP,
    "bybit_spot": VENUE_BYBIT_SPOT,
    "bybit-spot": VENUE_BYBIT_SPOT,
    "okx": VENUE_OKX_PERP,
    "okx_spot": VENUE_OKX_SPOT,
    "okx-spot": VENUE_OKX_SPOT,
    "alpaca": VENUE_ALPACA_EQUITY,
}

#: ``(exchange_name, market_type)`` as live-execution-svc configures itself.
_EXCHANGE_MARKET_TO_VENUE: dict[tuple[str, str], str] = {
    ("binance", "futures"): VENUE_BINANCE_GLOBAL_PERP,
    ("binance", "spot"): VENUE_BINANCE_GLOBAL_SPOT,
    ("binance_tr", "spot"): VENUE_BINANCE_TR_SPOT,
    ("binance-tr", "spot"): VENUE_BINANCE_TR_SPOT,
    ("bybit", "spot"): VENUE_BYBIT_SPOT,
    ("bybit", "futures"): VENUE_BYBIT_PERP,
    ("okx", "spot"): VENUE_OKX_SPOT,
    ("okx", "futures"): VENUE_OKX_PERP,
}


class UnknownVenueError(ValueError):
    """A venue could not be resolved. Never resolved by guessing."""


def normalize_venue(raw: str) -> str:
    """Validate and canonicalize a venue id.

    Raises :class:`UnknownVenueError` rather than passing an unrecognized id
    through: a typo'd venue that silently reaches execution is an order on the
    wrong exchange.
    """
    candidate = raw.strip().lower()
    if candidate in KNOWN_VENUES:
        return candidate
    raise UnknownVenueError(f"unknown venue {raw!r}; known venues: {sorted(KNOWN_VENUES)}")


def venue_from_exchange_label(label: str) -> str:
    """Map a market-data / bot exchange label to its execution venue."""
    key = label.strip().lower()
    venue = _EXCHANGE_LABEL_TO_VENUE.get(key)
    if venue is None:
        raise UnknownVenueError(
            f"no execution venue mapped for exchange label {label!r}; known labels: {sorted(_EXCHANGE_LABEL_TO_VENUE)}"
        )
    return venue


def venue_from_exchange_and_market(exchange_name: str, market_type: str) -> str:
    """Resolve the venue a service configured with these settings serves."""
    key = (exchange_name.strip().lower(), market_type.strip().lower())
    venue = _EXCHANGE_MARKET_TO_VENUE.get(key)
    if venue is None:
        raise UnknownVenueError(
            f"no venue for exchange={exchange_name!r} market_type={market_type!r}; "
            f"known combinations: {sorted(_EXCHANGE_MARKET_TO_VENUE)}"
        )
    return venue


#: Reverse of ``_EXCHANGE_MARKET_TO_VENUE``: the market a venue trades. Derived
#: so the two can never disagree.
_VENUE_TO_MARKET_TYPE: dict[str, str] = {
    venue_id: market for (_exchange, market), venue_id in _EXCHANGE_MARKET_TO_VENUE.items()
}


def env_market_type(venue: str, *, default: str = "futures") -> str:
    """Market a venue trades (``spot`` / ``futures``).

    A service that builds an adapter for a venue needs this: pointing the perp
    adapter at a spot venue compares a spot book against a futures account,
    which drifts on every cycle for a book that is correct. ``default`` covers
    ids with no market mapping (e.g. equities), where the caller decides.
    """
    return _VENUE_TO_MARKET_TYPE.get(venue.strip().lower(), default)


#: Exchanges where every venue draws on ONE wallet. OKX and Bybit both run
#: "unified" accounts: spot and derivatives share a single equity figure, so
#: ``okx-perp`` and ``okx-spot`` are two ways of trading the same funds, not two
#: accounts. Binance keeps its spot and futures wallets genuinely separate, as
#: does Binance TR, so those venues each stand alone.
_UNIFIED_ACCOUNT_EXCHANGES = frozenset({"okx", "bybit"})


def account_scope(venue: str) -> str:
    """The WALLET a venue draws on.

    Two venues sharing a scope share money. Anything summing balances across
    venues must count a scope once: on a unified account, adding ``okx-perp``
    and ``okx-spot`` reports twice the funds that exist — and a portfolio total
    that is silently double is worse than no total at all.

    Returns the exchange name for unified-account exchanges and the venue id
    otherwise, so a caller can group by this value without special-casing.
    """
    normalized = venue.strip().lower()
    head = normalized.rsplit("-", 1)[0]
    exchange = "binance_tr" if head == "binance-tr" else head.replace("-global", "")
    if exchange in _UNIFIED_ACCOUNT_EXCHANGES:
        return exchange
    return normalized


def has_execution_adapter(venue: str) -> bool:
    """False when the venue is named but not yet tradeable.

    Callers that are about to *place* an order should check this and refuse,
    rather than letting the mock-adapter fallback accept an order that reaches
    no exchange. Callers that merely *display* venues (a picker, a wallet) show
    it as unavailable instead of hiding it — an operator asking "why isn't Bybit
    here?" is worse served by absence than by a disabled row.
    """
    return venue.strip().lower() not in VENUES_WITHOUT_ADAPTER


def is_equity_venue_id(venue: str) -> bool:
    """True when the venue trades equity sessions."""
    return venue.strip().lower() in EQUITY_VENUES


def venue_for_symbol(symbol: str, *, crypto_default: str = LEGACY_CRYPTO_VENUE) -> str:
    """Best default venue for a symbol when no venue was specified.

    Symbol shape is the only signal available to producers that predate venues
    (the watchdog's auto-close path, a strategy with no venue configured): a
    plain ticker can only be equities, anything else takes the caller's crypto
    default. This is a *default*, not a router — once a venue is explicit it is
    never re-derived from the symbol.
    """
    if EQUITY_SYMBOL_PATTERN.match(symbol.strip().upper()):
        return VENUE_ALPACA_EQUITY
    return normalize_venue(crypto_default)
