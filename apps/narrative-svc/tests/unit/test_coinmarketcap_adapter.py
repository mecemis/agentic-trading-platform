"""CoinMarketCap adapter -- multi-horizon momentum + VC/listing tag signals.

Enriches the (CoinGecko-keyed) token records with what the free CoinGecko tier
lacks: momentum across 1h/7d/30d/60d/90d and CMC's curated tags (VC-fund
association, exchange listings). Keyed by CMC ``slug`` so it lines up with the
CoinGecko id for the major tokens; mismatches simply don't enrich (fail-soft).
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import CoinMarketCapMarketsAdapter
from narrative_svc.adapters.coinmarketcap import tag_signals

_NOW = datetime(2026, 6, 20, tzinfo=UTC)

_LISTINGS = {
    "data": [
        {
            "id": 1,
            "name": "Bitcoin",
            "symbol": "BTC",
            "slug": "bitcoin",
            "num_market_pairs": 12661,
            "quote": {
                "USD": {
                    "percent_change_1h": 0.16,
                    "percent_change_24h": 1.5,
                    "percent_change_7d": 3.5,
                    "percent_change_30d": -17.9,
                    "percent_change_60d": -16.2,
                    "percent_change_90d": -8.0,
                }
            },
            "tags": ["mineable", "pow", "a16z-portfolio", "pantera-capital-portfolio", "binance-listing", "layer-1"],
        },
        {
            "id": 99,
            "name": "NoQuote",
            "symbol": "NQ",
            "slug": "noquote",
            "quote": {"USD": {}},
            "tags": [],
        },
    ],
    "status": {"error_code": 0},
}


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://pro-api.coinmarketcap.com")


@pytest.mark.unit
def test_tag_signals_splits_vc_and_listings() -> None:
    sig = tag_signals(["a16z-portfolio", "pantera-capital-portfolio", "binance-listing", "layer-1", "defi"])
    assert sig["vc_funds"] == ["a16z-portfolio", "pantera-capital-portfolio"]
    assert sig["cex_listings"] == ["binance-listing"]


@pytest.mark.unit
async def test_fetch_sends_api_key_and_maps_momentum() -> None:
    seen: dict[str, str | None] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["key"] = req.headers.get("X-CMC_PRO_API_KEY")
        assert req.url.path.endswith("/v1/cryptocurrency/listings/latest")
        return httpx.Response(200, json=_LISTINGS)

    obs = await CoinMarketCapMarketsAdapter(_client(handler), "SECRET_KEY").fetch(_NOW)

    assert seen["key"] == "SECRET_KEY"
    btc = {o.metric: o for o in obs if o.entity_id == "bitcoin"}
    assert btc["price_change_7d"].value == pytest.approx(0.035)  # 3.5% -> fraction
    assert btc["price_change_30d"].value == pytest.approx(-0.179)
    assert btc["price_change_7d"].entity_type == "token"
    assert btc["price_change_7d"].source == "coinmarketcap"
    assert btc["price_change_7d"].meta["symbol"] == "BTC"
    assert btc["num_market_pairs"].value == 12661.0  # listing breadth across venues


@pytest.mark.unit
async def test_fetch_emits_vc_and_listing_signals() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_LISTINGS)

    obs = await CoinMarketCapMarketsAdapter(_client(handler), "k").fetch(_NOW)

    vc = next(o for o in obs if o.entity_id == "bitcoin" and o.metric == "vc_backed")
    assert vc.value == 2.0  # two VC-portfolio tags
    assert vc.meta["funds"] == ["a16z-portfolio", "pantera-capital-portfolio"]
    cex = next(o for o in obs if o.entity_id == "bitcoin" and o.metric == "cex_listed")
    assert cex.meta["exchanges"] == ["binance-listing"]


@pytest.mark.unit
async def test_fetch_skips_empty_quote_and_tags() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_LISTINGS)

    obs = await CoinMarketCapMarketsAdapter(_client(handler), "k").fetch(_NOW)

    assert not [o for o in obs if o.entity_id == "noquote"]  # no momentum, no tags -> nothing
    assert CoinMarketCapMarketsAdapter(_client(handler), "k").cost_tier == "free"
