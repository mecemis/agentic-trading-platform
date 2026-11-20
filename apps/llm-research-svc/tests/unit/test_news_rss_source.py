"""RSS news-store source tests — real feedparser over an in-memory feed."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from llm_research_svc.news.http import FetchResult
from llm_research_svc.news.models import PublishedAtPrecision
from llm_research_svc.news.robots import RobotsGate
from llm_research_svc.news.sources.rss import RssNewsSource, strip_html

FEED_URL = "https://feed.example/rss.xml"

FEED_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Example Crypto Wire</title>
    <item>
      <title>Bitcoin &amp; friends: ETF inflows hit a record</title>
      <link>https://pub.example/etf-inflows</link>
      <description>&lt;p&gt;Spot &lt;b&gt;Ethereum&lt;/b&gt; and Bitcoin funds saw inflows.&lt;/p&gt;</description>
      <pubDate>Mon, 06 Jul 2026 10:30:00 GMT</pubDate>
      <category>Markets</category>
    </item>
    <item>
      <title>No date on this one</title>
      <link>https://pub.example/undated</link>
      <description>Body text.</description>
    </item>
    <item>
      <title>Entry without a link is skipped</title>
      <description>orphan</description>
    </item>
  </channel>
</rss>
"""


@dataclass
class FakeFetcher:
    responses: dict[str, FetchResult] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)

    async def get(self, url: str) -> FetchResult:
        self.calls.append(url)
        if url not in self.responses:
            raise ConnectionError(f"unscripted url {url}")
        return self.responses[url]


def _source(fetcher: FakeFetcher) -> RssNewsSource:
    robots = RobotsGate(fetcher=fetcher, user_agent="testbot/1.0")
    return RssNewsSource(fetcher=fetcher, robots=robots, url=FEED_URL)


def _feed_ok(fetcher: FakeFetcher) -> None:
    fetcher.responses["https://feed.example/robots.txt"] = FetchResult(status_code=404, text="", final_url="")
    fetcher.responses[FEED_URL] = FetchResult(status_code=200, text=FEED_XML, final_url=FEED_URL)


@pytest.mark.unit
class TestRssNewsSource:
    async def test_parses_entries_into_drafts(self) -> None:
        fetcher = FakeFetcher()
        _feed_ok(fetcher)
        drafts = await _source(fetcher).fetch_index()
        assert len(drafts) == 2  # linkless entry skipped
        first = drafts[0]
        assert first.title == "Bitcoin & friends: ETF inflows hit a record"
        assert first.canonical_url == "https://pub.example/etf-inflows"
        assert first.publisher == "Example Crypto Wire"
        assert first.source == "rss"
        assert first.source_url == FEED_URL
        assert first.raw_tags == []  # categories are not tickers

    async def test_summary_is_html_stripped_and_stored(self) -> None:
        fetcher = FakeFetcher()
        _feed_ok(fetcher)
        drafts = await _source(fetcher).fetch_index()
        assert drafts[0].summary == "Spot Ethereum and Bitcoin funds saw inflows."

    async def test_pubdate_parsed_minute_precision(self) -> None:
        fetcher = FakeFetcher()
        _feed_ok(fetcher)
        drafts = await _source(fetcher).fetch_index()
        assert drafts[0].published_at.isoformat() == "2026-07-06T10:30:00+00:00"
        assert drafts[0].published_at_precision is PublishedAtPrecision.MINUTE

    async def test_missing_date_falls_back_to_now_unknown(self) -> None:
        fetcher = FakeFetcher()
        _feed_ok(fetcher)
        drafts = await _source(fetcher).fetch_index()
        assert drafts[1].published_at_precision is PublishedAtPrecision.UNKNOWN

    async def test_robots_disallow_returns_empty_without_fetching_feed(self) -> None:
        fetcher = FakeFetcher()
        fetcher.responses["https://feed.example/robots.txt"] = FetchResult(
            status_code=200, text="User-agent: *\nDisallow: /rss.xml\n", final_url=""
        )
        assert await _source(fetcher).fetch_index() == []
        assert FEED_URL not in fetcher.calls

    async def test_http_error_raises_for_worker_retry(self) -> None:
        fetcher = FakeFetcher()
        fetcher.responses["https://feed.example/robots.txt"] = FetchResult(status_code=404, text="", final_url="")
        fetcher.responses[FEED_URL] = FetchResult(status_code=503, text="", final_url="")
        with pytest.raises(RuntimeError, match="HTTP 503"):
            await _source(fetcher).fetch_index()

    def test_source_name_carries_feed_host(self) -> None:
        assert _source(FakeFetcher()).name == "rss:feed.example"

    async def test_feed_title_tagline_is_stripped(self) -> None:
        fetcher = FakeFetcher()
        fetcher.responses["https://feed.example/robots.txt"] = FetchResult(status_code=404, text="", final_url="")
        xml = FEED_XML.replace("Example Crypto Wire", "CoinDesk: Bitcoin, Ethereum, Crypto News")
        fetcher.responses[FEED_URL] = FetchResult(status_code=200, text=xml, final_url=FEED_URL)
        drafts = await _source(fetcher).fetch_index()
        assert drafts[0].publisher == "CoinDesk"


@pytest.mark.unit
class TestStripHtml:
    def test_strips_tags_and_normalizes_whitespace(self) -> None:
        assert strip_html("<p>a  <b>b</b>\n c</p>") == "a b c"
        assert strip_html("plain") == "plain"
