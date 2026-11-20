"""Finviz index parser tests — run against a saved real-page fixture."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from llm_research_svc.news.models import PublishedAtPrecision, canonical_dedup_key
from llm_research_svc.news.sources.finviz import (
    parse_finviz_news_html,
    parse_finviz_timestamp,
    ticker_to_asset,
)

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "finviz_news_sample.html"
INDEX_URL = "https://finviz.com/news?v=5"
NOW = datetime(2026, 7, 6, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def drafts():
    return parse_finviz_news_html(FIXTURE.read_text(), index_url=INDEX_URL, now=NOW)


@pytest.mark.unit
class TestParseFinvizNewsHtml:
    def test_parses_all_news_rows_and_skips_non_news_rows(self, drafts) -> None:
        assert len(drafts) == 6

    def test_first_row_fields(self, drafts) -> None:
        first = drafts[0]
        assert first.title.startswith("Michael Saylor's Strategy")
        assert first.publisher == "CoinDesk"
        assert first.canonical_url.startswith("https://www.coindesk.com/markets/2026/07/06/")
        assert first.raw_tags == ["BTCUSD"]
        assert first.source == "finviz"
        assert first.source_url == INDEX_URL

    def test_relative_timestamp(self, drafts) -> None:
        first = drafts[0]  # '38 min'
        assert first.published_at == NOW - timedelta(minutes=38)
        assert first.published_at_precision is PublishedAtPrecision.MINUTE

    def test_day_precision_timestamp(self, drafts) -> None:
        old = drafts[4]  # 'Jun-26'
        assert old.published_at == datetime(2026, 6, 26, tzinfo=UTC)
        assert old.published_at_precision is PublishedAtPrecision.DAY

    def test_multiple_ticker_badges(self, drafts) -> None:
        assert drafts[4].raw_tags == ["BTCUSD", "ETHUSD"]

    def test_empty_page_yields_no_drafts(self) -> None:
        assert parse_finviz_news_html("<html></html>", index_url=INDEX_URL, now=NOW) == []


@pytest.mark.unit
class TestParseFinvizTimestamp:
    def test_minutes(self) -> None:
        ts, precision = parse_finviz_timestamp("5 min", now=NOW)
        assert ts == NOW - timedelta(minutes=5)
        assert precision is PublishedAtPrecision.MINUTE

    def test_hours(self) -> None:
        ts, _ = parse_finviz_timestamp("3 hours", now=NOW)
        assert ts == NOW - timedelta(hours=3)

    def test_month_day_in_the_future_rolls_back_a_year(self) -> None:
        january = datetime(2026, 1, 2, tzinfo=UTC)
        ts, precision = parse_finviz_timestamp("Dec-31", now=january)
        assert ts == datetime(2025, 12, 31, tzinfo=UTC)
        assert precision is PublishedAtPrecision.DAY

    def test_unknown_label_falls_back_to_now(self) -> None:
        ts, precision = parse_finviz_timestamp("weird", now=NOW)
        assert ts == NOW
        assert precision is PublishedAtPrecision.UNKNOWN


@pytest.mark.unit
class TestNormalization:
    def test_ticker_to_asset(self) -> None:
        assert ticker_to_asset("BTCUSD") == "BTC"
        assert ticker_to_asset("ETHUSDT") == "ETH"
        assert ticker_to_asset("TRUMPUSD") == "TRUMP"
        assert ticker_to_asset("BTC") == "BTC"

    def test_dedup_key_ignores_tracking_params_and_case(self) -> None:
        a = canonical_dedup_key("https://example.com/Article?utm_source=x&utm_medium=y")
        b = canonical_dedup_key("https://example.com/article/")
        assert a == b

    def test_dedup_key_keeps_meaningful_query(self) -> None:
        a = canonical_dedup_key("https://example.com/article?id=1")
        b = canonical_dedup_key("https://example.com/article?id=2")
        assert a != b


@pytest.mark.unit
class TestStockTickerBadges:
    """Equities lane E2.4: /quote.ashx?t= badges parse like crypto badges."""

    def test_quote_badges_and_crypto_badges_collect_together(self) -> None:
        html = """
        <table>
          <tr class="news_table-row">
            <td class="news_date-cell">10:30AM</td>
            <td>
              <a class="nn-tab-link" href="https://pub.example.com/a1">Apple and Bitcoin rally together</a>
              <a href="/quote.ashx?t=AAPL">AAPL</a>
              <a href="/crypto_charts?t=BTCUSD">BTC</a>
              <span class="news_date-cell">Example Wire</span>
            </td>
          </tr>
        </table>
        """
        now = datetime(2026, 7, 13, 15, 0, tzinfo=UTC)
        drafts = parse_finviz_news_html(html, index_url="https://finviz.com/news.ashx", now=now)
        assert len(drafts) == 1
        assert drafts[0].raw_tags == ["AAPL", "BTCUSD"]

    def test_dotted_equity_badge_is_preserved_raw(self) -> None:
        html = """
        <table>
          <tr class="news_table-row">
            <td class="news_date-cell">10:30AM</td>
            <td>
              <a class="nn-tab-link" href="https://pub.example.com/a2">Berkshire results</a>
              <a href="/quote.ashx?t=BRK.B">BRK.B</a>
              <span class="news_date-cell">Example Wire</span>
            </td>
          </tr>
        </table>
        """
        now = datetime(2026, 7, 13, 15, 0, tzinfo=UTC)
        drafts = parse_finviz_news_html(html, index_url="https://finviz.com/news.ashx", now=now)
        assert drafts[0].raw_tags == ["BRK.B"], "raw tag kept; universe filtering happens in mapping"
