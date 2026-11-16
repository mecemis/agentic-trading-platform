"""Flat Binance symbol → platform dashed symbol.

The forward direction (``BTC-USDT`` → ``BTCUSDT``) is trivial and already lives
as a local helper in every module that needs it
(``backfill.fetcher.to_binance_symbol`` and friends). The *reverse* is not
trivial and had no home in this service: Binance's flat form drops the
base/quote boundary, so ``BTCUSDT`` must be split back without a separator.

Two consumers need it, both new: the liquidation WS stream (``!forceOrder@arr``
pushes every symbol on the venue, flat) and the squeeze universe scan
(``/fapi/v1/ticker/24hr`` returns the whole venue, flat). Both receive symbols
they did not ask for, so neither can look the mapping up from a request it made.

Resolution is by **longest matching quote suffix** against the USDⓈ-M quote
assets. Longest-first matters: a naive membership test would split ``BTCUSDC``
on ``USD`` if ``USD`` were checked first. Nothing here does I/O — the
authoritative mapping is Binance's ``exchangeInfo`` ``baseAsset``/``quoteAsset``,
which the universe module already fetches; this is the cheap path for streams
where a lookup per message would be absurd.
"""

from __future__ import annotations

#: USDⓈ-M futures quote assets, longest first so suffix matching is unambiguous.
#: Order is load-bearing — see module docstring.
USDS_M_QUOTE_ASSETS: tuple[str, ...] = ("FDUSD", "BUSD", "TUSD", "USDT", "USDC")


def from_binance_symbol(flat: str) -> str | None:
    """``BTCUSDT`` → ``BTC-USDT``. None when no known quote asset matches.

    Returning None rather than guessing is deliberate: the caller is processing
    a venue-wide firehose, and a symbol whose quote we cannot identify (a
    coin-margined contract that slipped in, a new quote asset Binance added) is
    a symbol we must skip, not one we should persist under a fabricated pair.
    """
    normalized = flat.strip().upper()
    if not normalized:
        return None
    # Dated delivery contracts (``BTCUSDT_250926``) ride the same USDⓈ-M streams
    # as perpetuals but are a different instrument with their own OI and funding
    # (none). Storing them beside the perp series would silently corrupt it.
    if "_" in normalized:
        return None
    for quote in USDS_M_QUOTE_ASSETS:
        if normalized.endswith(quote) and len(normalized) > len(quote):
            return f"{normalized[: -len(quote)]}-{quote}"
    return None
