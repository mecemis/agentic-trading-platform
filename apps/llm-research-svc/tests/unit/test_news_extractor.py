"""Extractor + robots gate tests — no network, injected fetchers."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from llm_research_svc.news.extractor import ArticleExtractor, extract_paragraph_text
from llm_research_svc.news.http import FetchResult
from llm_research_svc.news.models import ContentStatus
from llm_research_svc.news.robots import RobotsGate

UA = "agentic-trading-platform-news/0.1"

_LONG_P = (
    "This is a substantial article paragraph that easily clears the minimum length requirement for extraction. " * 3
)


@dataclass
class FakeFetcher:
    """Scripted fetcher: url -> FetchResult (or exception)."""

    responses: dict[str, FetchResult] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)

    async def get(self, url: str) -> FetchResult:
        self.calls.append(url)
        if url not in self.responses:
            raise ConnectionError(f"unscripted url {url}")
        return self.responses[url]


def _html(status: int = 200, text: str = "", content_type: str = "text/html", truncated: bool = False) -> FetchResult:
    return FetchResult(status_code=status, text=text, final_url="", content_type=content_type, truncated=truncated)


def _allow_all_robots(host: str = "https://pub.example") -> tuple[str, FetchResult]:
    return f"{host}/robots.txt", _html(status=404)


@pytest.mark.unit
class TestExtractParagraphText:
    def test_collects_substantial_paragraphs_and_skips_boilerplate(self) -> None:
        nav_p = "Navigation boilerplate paragraph that is long enough to pass the minimum length filter easily."
        footer_p = "Footer boilerplate paragraph that is long enough to pass the minimum length filter easily too."
        html = f"""
        <html><body>
          <nav><p>{nav_p}</p></nav>
          <script>var x = 1;</script>
          <p>{_LONG_P}</p>
          <p>short</p>
          <footer><p>{footer_p}</p></footer>
        </body></html>
        """
        text = extract_paragraph_text(html)
        assert _LONG_P.strip()[:40] in text
        assert nav_p not in text
        assert footer_p not in text
        assert "short" not in text
        assert "var x" not in text


@pytest.mark.unit
class TestArticleExtractor:
    async def _extractor(self, fetcher: FakeFetcher) -> ArticleExtractor:
        return ArticleExtractor(fetcher=fetcher, robots=RobotsGate(fetcher=fetcher, user_agent=UA))

    async def test_happy_path_extracts_body(self) -> None:
        fetcher = FakeFetcher()
        robots_url, robots_resp = _allow_all_robots()
        fetcher.responses[robots_url] = robots_resp
        fetcher.responses["https://pub.example/story"] = _html(text=f"<p>{_LONG_P}</p><p>{_LONG_P}</p>")
        result = await (await self._extractor(fetcher)).extract("https://pub.example/story")
        assert result.status is ContentStatus.EXTRACTED
        assert _LONG_P.strip()[:40] in result.body

    async def test_robots_disallow_skips_without_fetching_article(self) -> None:
        fetcher = FakeFetcher()
        fetcher.responses["https://pub.example/robots.txt"] = _html(text="User-agent: *\nDisallow: /story\n")
        result = await (await self._extractor(fetcher)).extract("https://pub.example/story")
        assert result.status is ContentStatus.SKIPPED_ROBOTS
        assert "https://pub.example/story" not in fetcher.calls

    async def test_robots_fetch_error_fails_closed(self) -> None:
        fetcher = FakeFetcher()  # robots.txt unscripted -> ConnectionError
        result = await (await self._extractor(fetcher)).extract("https://pub.example/story")
        assert result.status is ContentStatus.SKIPPED_ROBOTS

    async def test_forbidden_status_is_recorded_as_paywall(self) -> None:
        fetcher = FakeFetcher()
        robots_url, robots_resp = _allow_all_robots()
        fetcher.responses[robots_url] = robots_resp
        fetcher.responses["https://pub.example/story"] = _html(status=403)
        result = await (await self._extractor(fetcher)).extract("https://pub.example/story")
        assert result.status is ContentStatus.SKIPPED_PAYWALL

    async def test_paywall_marker_with_thin_text(self) -> None:
        fetcher = FakeFetcher()
        robots_url, robots_resp = _allow_all_robots()
        fetcher.responses[robots_url] = robots_resp
        fetcher.responses["https://pub.example/story"] = _html(
            text="<p>Subscribe to continue reading this story today.</p>"
        )
        result = await (await self._extractor(fetcher)).extract("https://pub.example/story")
        assert result.status is ContentStatus.SKIPPED_PAYWALL

    async def test_truncated_response_is_too_large(self) -> None:
        fetcher = FakeFetcher()
        robots_url, robots_resp = _allow_all_robots()
        fetcher.responses[robots_url] = robots_resp
        fetcher.responses["https://pub.example/story"] = _html(text="x", truncated=True)
        result = await (await self._extractor(fetcher)).extract("https://pub.example/story")
        assert result.status is ContentStatus.TOO_LARGE

    async def test_non_html_content_type_unsupported(self) -> None:
        fetcher = FakeFetcher()
        robots_url, robots_resp = _allow_all_robots()
        fetcher.responses[robots_url] = robots_resp
        fetcher.responses["https://pub.example/story"] = _html(text="%PDF-1.4", content_type="application/pdf")
        result = await (await self._extractor(fetcher)).extract("https://pub.example/story")
        assert result.status is ContentStatus.UNSUPPORTED

    async def test_non_http_url_unsupported(self) -> None:
        fetcher = FakeFetcher()
        result = await (await self._extractor(fetcher)).extract("ftp://pub.example/story")
        assert result.status is ContentStatus.UNSUPPORTED


@pytest.mark.unit
class TestRobotsGate:
    async def test_rules_are_cached_per_host(self) -> None:
        fetcher = FakeFetcher()
        fetcher.responses["https://pub.example/robots.txt"] = _html(text="User-agent: *\nAllow: /\n")
        gate = RobotsGate(fetcher=fetcher, user_agent=UA)
        assert await gate.allowed("https://pub.example/a")
        assert await gate.allowed("https://pub.example/b")
        assert fetcher.calls.count("https://pub.example/robots.txt") == 1
