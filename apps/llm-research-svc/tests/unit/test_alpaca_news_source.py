"""US-equity news arrives tagged, or it does not arrive.

Equity news sat at zero tagged articles for months while the store filled with
crypto: the feeds were crypto publishers plus two general market RSS feeds, and
nothing attached a headline to a ticker. So what these pin is the tagging, not
the plumbing — an untagged equity article is indistinguishable from no article.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from llm_research_svc.news.mapping import AssetMapper
from llm_research_svc.news.models import MatchSource, Relevance
from llm_research_svc.news.sources.alpaca_news import parse_alpaca_news

pytestmark = pytest.mark.unit

NOW = datetime(2026, 8, 19, 12, 0, tzinfo=UTC)


def _payload(*items: dict) -> dict:
    return {"news": list(items)}


def _item(**over: object) -> dict:
    base = {
        "headline": "NVIDIA Supplier SK Hynix Rolls Out $29 Billion Buyback",
        "url": "https://www.benzinga.com/news/26/08/nvda-skhy",
        "source": "benzinga",
        "created_at": "2026-08-19T10:28:00Z",
        "symbols": ["NVDA", "SKHY"],
        "summary": "Memory supplier announces buyback.",
    }
    base.update(over)
    return base


def test_the_symbol_array_becomes_the_articles_tags() -> None:
    (draft,) = parse_alpaca_news(_payload(_item()), now=NOW)
    assert draft.raw_tags == ["NVDA", "SKHY"]
    assert draft.publisher == "benzinga"
    assert draft.source == "alpaca_news"
    assert draft.published_at == datetime(2026, 8, 19, 10, 28, tzinfo=UTC)


def test_an_item_with_no_public_url_is_dropped() -> None:
    # No URL means no dedup key and nothing to open — it is not an article.
    assert parse_alpaca_news(_payload(_item(url="")), now=NOW) == []


def test_a_missing_timestamp_falls_back_to_now_rather_than_1970() -> None:
    (draft,) = parse_alpaca_news(_payload(_item(created_at=None)), now=NOW)
    assert draft.published_at == NOW


def test_a_tagged_ticker_in_the_universe_resolves_to_that_symbol() -> None:
    mapper = AssetMapper(universe=["BTC-USDT"], equity_universe=["NVDA"])
    (draft,) = parse_alpaca_news(_payload(_item(symbols=["NVDA"])), now=NOW)

    (mapping,) = [m for m in mapper.map_article(title=draft.title, body="", raw_tags=draft.raw_tags)]
    assert mapping.asset == "NVDA"
    assert mapping.symbol == "NVDA"
    assert mapping.relevance is Relevance.DIRECT
    assert mapping.match_source is MatchSource.FINVIZ_TAG


def test_an_ordinary_word_ticker_still_cannot_match_from_prose() -> None:
    # V, MA, HD, KO are the reason equity tags are explicit-only: a headline
    # containing "V" must not become Visa news.
    mapper = AssetMapper(universe=["BTC-USDT"], equity_universe=["V", "MA"])
    hits = mapper.map_article(title="A V-shaped recovery in MA rates", body="", raw_tags=[])
    assert [h.asset for h in hits if h.asset in {"V", "MA"}] == []


def test_a_live_universe_widens_tagging_without_rebuilding_the_mapper() -> None:
    # The universe follows what the platform ingests; adopting a name must not
    # require a restart before its news is attributable.
    universe: set[str] = {"NVDA"}
    mapper = AssetMapper(universe=["BTC-USDT"], equity_universe=universe)

    before = mapper.map_article(title="Immunovant data", body="", raw_tags=["IMVT"])
    assert [m.symbol for m in before] == [None]

    universe.add("IMVT")
    after = mapper.map_article(title="Immunovant data", body="", raw_tags=["IMVT"])
    assert [m.symbol for m in after] == ["IMVT"]
