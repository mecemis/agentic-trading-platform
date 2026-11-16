"""Liquidity-ranked Binance USDⓈ-M perpetual universe, refreshed on a slow loop.

The platform's live symbol list has always been a hand-maintained constant of
~8 majors. That is right for the capital path — you do not want the traded
universe drifting on its own — but wrong for a *scanner*. Squeezes concentrate
in mid-cap perps, not in BTC and ETH, so a squeeze surface restricted to the
majors would be permanently empty of the thing it exists to find.

This module answers "which ~120 perps are worth watching today" with two cheap
venue-wide calls and no per-symbol cost:

  * ``/fapi/v1/exchangeInfo`` — filters to contracts that are actually
    PERPETUAL and TRADING. Skipping this would silently admit dated delivery
    futures (``BTCUSDT_250926``), which have their own open interest and no
    funding, into a table whose consumers assume perp semantics.
  * ``/fapi/v1/ticker/24hr`` (no symbol) — one response carrying every
    symbol's 24h quote volume, used to rank.

Ranking by **quote volume, not open interest**, is deliberate: OI is one of the
signals being measured, and ranking the universe by it would bias membership
toward exactly the state the scanner is looking for. Volume is the neutral
liquidity proxy.

Pure parsing (``rank_perp_universe``) is separated from I/O (``fetch_perp_universe``)
so the selection rules are unit-testable without network. This module deliberately
imports no logger: it stays clear of the ``platform_config`` ↔
``platform_observability`` circular-import landmine (a module that reaches
observability first, cold, gets a partially-initialised import error), and the
caller is better placed to log the outcome anyway. ``fetch_perp_universe``
therefore returns ``None`` for "the venue call failed" and ``[]`` for "the call
worked and nothing qualified" — two situations that warrant different reactions.
"""

from __future__ import annotations

from typing import Any

import httpx

from market_data_svc.binance_symbols import from_binance_symbol

_EXCHANGE_INFO_PATH = "/fapi/v1/exchangeInfo"
_TICKER_24H_PATH = "/fapi/v1/ticker/24hr"

_PERPETUAL = "PERPETUAL"
_TRADING = "TRADING"


def tradable_perp_symbols(exchange_info: dict[str, Any], *, quote_assets: frozenset[str]) -> set[str]:
    """Flat Binance symbols that are live perpetuals quoted in ``quote_assets``."""
    live: set[str] = set()
    for entry in exchange_info.get("symbols", []):
        if not isinstance(entry, dict):
            continue
        if entry.get("contractType") != _PERPETUAL or entry.get("status") != _TRADING:
            continue
        if str(entry.get("quoteAsset", "")) not in quote_assets:
            continue
        symbol = entry.get("symbol")
        if isinstance(symbol, str):
            live.add(symbol)
    return live


def rank_perp_universe(
    tickers: list[dict[str, Any]],
    *,
    tradable: set[str],
    limit: int,
    min_quote_volume: float = 0.0,
) -> list[str]:
    """Top ``limit`` platform symbols by 24h quote volume, descending.

    ``tradable`` gates membership; a ticker for a symbol that is not a live
    perpetual is dropped rather than ranked. Symbols whose flat form cannot be
    split into base/quote are dropped too — persisting a fabricated pair would
    be worse than omitting a candidate.
    """
    scored: list[tuple[float, str]] = []
    for ticker in tickers:
        if not isinstance(ticker, dict):
            continue
        flat = ticker.get("symbol")
        if not isinstance(flat, str) or flat not in tradable:
            continue
        try:
            volume = float(ticker.get("quoteVolume", 0.0))
        except (TypeError, ValueError):
            continue
        if volume < min_quote_volume:
            continue
        symbol = from_binance_symbol(flat)
        if symbol is None:
            continue
        scored.append((volume, symbol))

    # Sort by volume desc, then symbol asc so ties are deterministic — a
    # universe that reshuffles between refreshes for no reason would churn
    # subscriptions and make the scan history hard to reason about.
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [symbol for _, symbol in scored[:limit]]


async def fetch_perp_universe(
    client: httpx.AsyncClient,
    *,
    limit: int,
    quote_assets: frozenset[str] = frozenset({"USDT"}),
    min_quote_volume: float = 0.0,
) -> list[str] | None:
    """Fetch and rank the perp universe. ``None`` when the venue call failed.

    The None/[] distinction matters to the caller: a failed fetch means "keep
    the universe you already have", while an empty result means "the venue
    answered and nothing qualified" — collapsing both to [] would let one bad
    minute at Binance silently empty the scanner.
    """
    try:
        info_resp = await client.get(_EXCHANGE_INFO_PATH)
        info_resp.raise_for_status()
        ticker_resp = await client.get(_TICKER_24H_PATH)
        ticker_resp.raise_for_status()
    except httpx.HTTPError:
        return None

    info = info_resp.json()
    tickers = ticker_resp.json()
    if not isinstance(info, dict) or not isinstance(tickers, list):
        return None

    tradable = tradable_perp_symbols(info, quote_assets=quote_assets)
    return rank_perp_universe(tickers, tradable=tradable, limit=limit, min_quote_volume=min_quote_volume)
