"""Article → asset/pair mapping with alias support and ambiguity guards.

Mapping rules, most to least trusted:

1. **Source ticker tags** (Finviz badges) — ``direct``, confidence 1.0.
2. **Alias in the title** — ``direct``, 0.9. Names ('Bitcoin', 'Solana') match
   case-insensitively as whole words; bare tickers ('BTC', 'SOL') match only
   as uppercase whole words, so prose like 'sol' or 'ada' never maps.
3. **Alias in the body** — ``direct``, 0.6 (body mentions are weaker signal).
4. **Ecosystem terms** ('Arbitrum' → ETH) — ``indirect``, 0.6.
5. **Broad-market vocabulary** — ``broad_market`` for the whole configured
   universe, 0.5, only when nothing asset-specific matched (a BTC article is
   BTC news, not market news).

Ambiguity guard: collision-prone tickers whose names are ordinary words or
public figures (TRUMP, ONE, SUN, OP, NEAR, …) are **text-deny-listed** — they
map only from an explicit source tag, never from free text.

Assets resolve to the canonical platform pair (``BTC`` → ``BTC-USDT``) when
the asset is in the configured universe; other assets are stored with
``symbol=NULL`` so pair queries ignore them but the mapping survives future
universe growth.
"""

from __future__ import annotations

import re
from collections.abc import Set as AbstractSet

from llm_research_svc.news.models import AssetMapping, MatchSource, Relevance
from llm_research_svc.news.sources.finviz import ticker_to_asset

# Base asset → human-name aliases (case-insensitive whole-word match).
# The bare ticker itself is matched uppercase-only and need not be listed.
_NAME_ALIASES: dict[str, tuple[str, ...]] = {
    "BTC": ("bitcoin", "xbt"),
    "ETH": ("ethereum", "ether"),
    "SOL": ("solana",),
    "XRP": ("ripple",),
    "BNB": ("binance coin",),
    "DOGE": ("dogecoin",),
    "AVAX": ("avalanche",),
    "ADA": ("cardano",),
    "LINK": ("chainlink",),
    "LTC": ("litecoin",),
    "DOT": ("polkadot",),
    "MATIC": ("polygon",),
    "TRX": ("tron",),
    "XLM": ("stellar lumens", "stellar"),
    "SHIB": ("shiba inu",),
    "UNI": ("uniswap",),
    "AAVE": ("aave",),
    "PEPE": ("pepe coin", "pepecoin"),
    "TRUMP": ("official trump",),
}

# Tickers that collide with ordinary words / public figures: never matched in
# free text, only trusted from an explicit source tag (e.g. a Finviz badge).
_TEXT_DENYLIST: frozenset[str] = frozenset(
    {"TRUMP", "ONE", "SUN", "OP", "NEAR", "FLOW", "GAS", "APE", "CHZ", "IMX", "ARB"}
)

# Ecosystem term → parent asset (indirect relevance).
_ECOSYSTEM_TERMS: dict[str, str] = {
    "arbitrum": "ETH",
    "optimism": "ETH",
    "base chain": "ETH",
    "layer 2": "ETH",
    "erc-20": "ETH",
    "lightning network": "BTC",
    "ordinals": "BTC",
    "wrapped bitcoin": "BTC",
    "spl token": "SOL",
    "binance smart chain": "BNB",
    "bnb chain": "BNB",
}

# Vocabulary that marks market-wide coverage (mapped to the whole universe).
_BROAD_MARKET_TERMS: tuple[str, ...] = (
    "crypto market",
    "cryptocurrency market",
    "crypto markets",
    "digital asset market",
    "altcoin",
    "altcoins",
    "total market cap",
    "crypto regulation",
    "crypto etf",
    "federal reserve",
    "rate cut",
    "rate hike",
    "sec ",
    " cftc",
    "stablecoin bill",
    "market-wide",
    "bull market",
    "bear market",
)

_CONFIDENCE = {
    MatchSource.FINVIZ_TAG: 1.0,
    MatchSource.ALIAS_TITLE: 0.9,
    MatchSource.ALIAS_BODY: 0.6,
    MatchSource.ECOSYSTEM: 0.6,
    MatchSource.MARKET_WIDE: 0.5,
}

# Precedence for collapsing multiple hits on the same (asset, relevance).
_SOURCE_RANK = {
    MatchSource.FINVIZ_TAG: 0,
    MatchSource.ALIAS_TITLE: 1,
    MatchSource.ALIAS_BODY: 2,
    MatchSource.ECOSYSTEM: 3,
    MatchSource.MARKET_WIDE: 4,
}


def _whole_word(term: str, text: str, *, case_sensitive: bool) -> bool:
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", text, flags) is not None


class AssetMapper:
    """Maps one article's title/body/tags to asset relevance edges."""

    def __init__(
        self,
        *,
        universe: list[str],
        equity_universe: list[str] | AbstractSet[str] | None = None,
    ) -> None:
        # 'BTC-USDT' → {'BTC': 'BTC-USDT'}
        self._pair_by_asset = {pair.split("-", 1)[0].upper(): pair for pair in universe}
        # Equity tickers (equities lane E2.4) resolve ONLY from explicit
        # source tags (Finviz /quote.ashx badges, Alpaca news symbol arrays) —
        # never from free text: tickers like V, MA, HD, KO are ordinary
        # words/letters and would map everywhere. Symbol = the plain ticker.
        #
        # A *set* passed here is kept by reference, not copied: the equity
        # universe follows what the platform ingests, and widening it should
        # widen tagging on the next article rather than at the next restart.
        if isinstance(equity_universe, AbstractSet):
            self._equity_universe: AbstractSet[str] = equity_universe
        else:
            self._equity_universe = frozenset(t.strip().upper() for t in (equity_universe or []) if t.strip())

    def _pair_for(self, asset: str) -> str | None:
        return self._pair_by_asset.get(asset)

    def _symbol_for_tag(self, asset: str) -> str | None:
        """Platform symbol for an explicitly-tagged asset (pair or equity)."""
        pair = self._pair_for(asset)
        if pair is not None:
            return pair
        if asset in self._equity_universe:
            return asset
        return None

    def map_article(self, *, title: str, body: str, raw_tags: list[str]) -> list[AssetMapping]:
        hits: list[AssetMapping] = []
        hits.extend(self._map_tags(raw_tags))
        hits.extend(self._map_aliases(title, MatchSource.ALIAS_TITLE))
        if body:
            hits.extend(self._map_aliases(body, MatchSource.ALIAS_BODY))
        hits.extend(self._map_ecosystem(f"{title}\n{body}"))

        deduped = self._collapse(hits)
        if not any(m.relevance is not Relevance.BROAD_MARKET for m in deduped):
            deduped.extend(self._map_broad_market(f"{title}\n{body}"))
        return self._collapse(deduped)

    def _map_tags(self, raw_tags: list[str]) -> list[AssetMapping]:
        out = []
        for tag in raw_tags:
            asset = ticker_to_asset(tag)
            out.append(
                AssetMapping(
                    asset=asset,
                    symbol=self._symbol_for_tag(asset),
                    relevance=Relevance.DIRECT,
                    match_source=MatchSource.FINVIZ_TAG,
                    matched_alias=tag,
                    confidence=_CONFIDENCE[MatchSource.FINVIZ_TAG],
                )
            )
        return out

    def _map_aliases(self, text: str, source: MatchSource) -> list[AssetMapping]:
        out = []
        for asset, names in _NAME_ALIASES.items():
            matched = next((n for n in names if _whole_word(n, text, case_sensitive=False)), None)
            if matched is None and asset not in _TEXT_DENYLIST and _whole_word(asset, text, case_sensitive=True):
                matched = asset
            if matched is not None:
                out.append(
                    AssetMapping(
                        asset=asset,
                        symbol=self._pair_for(asset),
                        relevance=Relevance.DIRECT,
                        match_source=source,
                        matched_alias=matched,
                        confidence=_CONFIDENCE[source],
                    )
                )
        # Universe tickers without a name-alias entry still match as tickers.
        for asset in self._pair_by_asset:
            if asset in _NAME_ALIASES or asset in _TEXT_DENYLIST:
                continue
            if _whole_word(asset, text, case_sensitive=True):
                out.append(
                    AssetMapping(
                        asset=asset,
                        symbol=self._pair_for(asset),
                        relevance=Relevance.DIRECT,
                        match_source=source,
                        matched_alias=asset,
                        confidence=_CONFIDENCE[source],
                    )
                )
        return out

    def _map_ecosystem(self, text: str) -> list[AssetMapping]:
        out = []
        for term, asset in _ECOSYSTEM_TERMS.items():
            if _whole_word(term, text, case_sensitive=False):
                out.append(
                    AssetMapping(
                        asset=asset,
                        symbol=self._pair_for(asset),
                        relevance=Relevance.INDIRECT,
                        match_source=MatchSource.ECOSYSTEM,
                        matched_alias=term,
                        confidence=_CONFIDENCE[MatchSource.ECOSYSTEM],
                    )
                )
        return out

    def _map_broad_market(self, text: str) -> list[AssetMapping]:
        lowered = text.lower()
        matched = next((t for t in _BROAD_MARKET_TERMS if t in lowered), None)
        if matched is None:
            return []
        return [
            AssetMapping(
                asset=asset,
                symbol=pair,
                relevance=Relevance.BROAD_MARKET,
                match_source=MatchSource.MARKET_WIDE,
                matched_alias=matched.strip(),
                confidence=_CONFIDENCE[MatchSource.MARKET_WIDE],
            )
            for asset, pair in self._pair_by_asset.items()
        ]

    @staticmethod
    def _collapse(hits: list[AssetMapping]) -> list[AssetMapping]:
        """Keep the most trusted hit per (asset, relevance)."""
        best: dict[tuple[str, Relevance], AssetMapping] = {}
        for hit in hits:
            key = (hit.asset, hit.relevance)
            current = best.get(key)
            if current is None or _SOURCE_RANK[hit.match_source] < _SOURCE_RANK[current.match_source]:
                best[key] = hit
        return list(best.values())
