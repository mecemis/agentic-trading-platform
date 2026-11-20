"""Asset mapping tests — alias matching, ambiguity guards, relevance levels."""

from __future__ import annotations

import pytest
from llm_research_svc.news.mapping import AssetMapper
from llm_research_svc.news.models import MatchSource, Relevance

UNIVERSE = ["BTC-USDT", "ETH-USDT", "SOL-USDT", "XRP-USDT"]


@pytest.fixture
def mapper() -> AssetMapper:
    return AssetMapper(universe=UNIVERSE)


def _by_asset(mappings, asset):
    return [m for m in mappings if m.asset == asset]


@pytest.mark.unit
class TestDirectMapping:
    def test_finviz_tag_maps_direct_with_pair(self, mapper: AssetMapper) -> None:
        out = mapper.map_article(title="Some headline", body="", raw_tags=["BTCUSD"])
        (btc,) = _by_asset(out, "BTC")
        assert btc.relevance is Relevance.DIRECT
        assert btc.match_source is MatchSource.FINVIZ_TAG
        assert btc.symbol == "BTC-USDT"
        assert btc.confidence == 1.0

    def test_name_alias_in_title_is_case_insensitive(self, mapper: AssetMapper) -> None:
        out = mapper.map_article(title="ripple wins in court", body="", raw_tags=[])
        (xrp,) = _by_asset(out, "XRP")
        assert xrp.match_source is MatchSource.ALIAS_TITLE
        assert xrp.matched_alias == "ripple"

    def test_bare_ticker_matches_only_uppercase(self, mapper: AssetMapper) -> None:
        assert _by_asset(mapper.map_article(title="SOL rallies 10%", body="", raw_tags=[]), "SOL")
        assert not _by_asset(mapper.map_article(title="the sol of the market", body="", raw_tags=[]), "SOL")

    def test_substring_does_not_match(self, mapper: AssetMapper) -> None:
        # 'BTCS' (a company) must not map to BTC.
        out = mapper.map_article(title="BTCS Inc. reports earnings", body="", raw_tags=[])
        assert not _by_asset(out, "BTC")

    def test_body_alias_maps_with_lower_confidence(self, mapper: AssetMapper) -> None:
        out = mapper.map_article(title="Market roundup", body="Ethereum devs shipped Pectra.", raw_tags=[])
        (eth,) = _by_asset(out, "ETH")
        assert eth.match_source is MatchSource.ALIAS_BODY
        assert eth.confidence < 0.9

    def test_out_of_universe_asset_has_no_symbol(self, mapper: AssetMapper) -> None:
        out = mapper.map_article(title="Dogecoin jumps", body="", raw_tags=[])
        (doge,) = _by_asset(out, "DOGE")
        assert doge.symbol is None


@pytest.mark.unit
class TestAmbiguityGuards:
    def test_denylisted_ticker_never_matches_from_text(self, mapper: AssetMapper) -> None:
        out = mapper.map_article(title="TRUMP signs executive order on tariffs", body="", raw_tags=[])
        assert not _by_asset(out, "TRUMP")

    def test_denylisted_ticker_still_maps_from_source_tag(self, mapper: AssetMapper) -> None:
        out = mapper.map_article(title="Official Trump token slides", body="", raw_tags=["TRUMPUSD"])
        hits = _by_asset(out, "TRUMP")
        assert hits and hits[0].match_source is MatchSource.FINVIZ_TAG


@pytest.mark.unit
class TestIndirectAndBroad:
    def test_ecosystem_term_maps_indirect(self, mapper: AssetMapper) -> None:
        out = mapper.map_article(title="Arbitrum TVL hits record", body="", raw_tags=[])
        eth = _by_asset(out, "ETH")
        assert any(m.relevance is Relevance.INDIRECT and m.match_source is MatchSource.ECOSYSTEM for m in eth)

    def test_broad_market_applies_to_whole_universe_when_nothing_specific(self, mapper: AssetMapper) -> None:
        out = mapper.map_article(title="Fed rate cut lifts risk assets", body="", raw_tags=[])
        assert {m.asset for m in out} == {"BTC", "ETH", "SOL", "XRP"}
        assert all(m.relevance is Relevance.BROAD_MARKET for m in out)

    def test_broad_market_suppressed_when_direct_hit_exists(self, mapper: AssetMapper) -> None:
        out = mapper.map_article(title="Bitcoin rallies as crypto market recovers", body="", raw_tags=[])
        assert all(m.relevance is not Relevance.BROAD_MARKET for m in out)

    def test_no_terms_no_mappings(self, mapper: AssetMapper) -> None:
        assert mapper.map_article(title="Weather improves in Iowa", body="", raw_tags=[]) == []


@pytest.mark.unit
class TestCollapse:
    def test_most_trusted_source_wins_per_asset(self, mapper: AssetMapper) -> None:
        out = mapper.map_article(title="Bitcoin ETF inflows", body="bitcoin bitcoin", raw_tags=["BTCUSD"])
        (btc,) = [m for m in out if m.asset == "BTC" and m.relevance is Relevance.DIRECT]
        assert btc.match_source is MatchSource.FINVIZ_TAG


EQUITY_UNIVERSE = ["AAPL", "MSFT", "V", "MA", "HD"]


@pytest.fixture
def equity_mapper() -> AssetMapper:
    return AssetMapper(universe=UNIVERSE, equity_universe=EQUITY_UNIVERSE)


@pytest.mark.unit
class TestEquityMapping:
    """Equities lane E2.4: equity tickers resolve from badges only."""

    def test_equity_badge_maps_direct_with_plain_ticker_symbol(self, equity_mapper: AssetMapper) -> None:
        out = equity_mapper.map_article(title="Apple beats on earnings", body="", raw_tags=["AAPL"])
        (aapl,) = _by_asset(out, "AAPL")
        assert aapl.relevance is Relevance.DIRECT
        assert aapl.match_source is MatchSource.FINVIZ_TAG
        assert aapl.symbol == "AAPL", "equity symbol is the plain ticker, not a pair"
        assert aapl.confidence == 1.0

    def test_badge_outside_equity_universe_keeps_null_symbol(self, equity_mapper: AssetMapper) -> None:
        out = equity_mapper.map_article(title="MicroStrategy adds BTC", body="", raw_tags=["MSTR"])
        (mstr,) = _by_asset(out, "MSTR")
        assert mstr.symbol is None, "mapping survives, pair/symbol queries ignore it"

    def test_equity_tickers_never_match_free_text(self, equity_mapper: AssetMapper) -> None:
        # V / MA / HD are ordinary words or letters — text must not map them.
        out = equity_mapper.map_article(
            title="Visa and Mastercard rally; V and MA lead while HD lags",
            body="",
            raw_tags=[],
        )
        assert not _by_asset(out, "V")
        assert not _by_asset(out, "MA")
        assert not _by_asset(out, "HD")

    def test_crypto_badge_resolution_unchanged(self, equity_mapper: AssetMapper) -> None:
        out = equity_mapper.map_article(title="x", body="", raw_tags=["BTCUSD"])
        (btc,) = _by_asset(out, "BTC")
        assert btc.symbol == "BTC-USDT"

    def test_mixed_badges_map_both_lanes(self, equity_mapper: AssetMapper) -> None:
        out = equity_mapper.map_article(title="Coinbase effect", body="", raw_tags=["BTCUSD", "AAPL"])
        assert _by_asset(out, "BTC")[0].symbol == "BTC-USDT"
        assert _by_asset(out, "AAPL")[0].symbol == "AAPL"
