"""Best-effort article body extraction from the original publisher page.

Compliance first: the publisher's robots.txt is checked at runtime before any
fetch; paywalls and anti-bot responses are respected (recorded, never worked
around). Extraction itself is a dependency-free readability-lite pass over
``<p>`` tags — good enough for LLM analysis input, with the outcome always
recorded in ``content_status`` so a headline-only article is never mistaken
for a full one.
"""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser

from llm_research_svc.news.http import HttpFetcher
from llm_research_svc.news.models import ContentStatus
from llm_research_svc.news.robots import RobotsGate
from platform_observability import get_logger

logger = get_logger(__name__)

_PAYWALL_STATUS = {401, 402, 403}
_PAYWALL_MARKERS = (
    "subscribe to continue",
    "subscription required",
    "sign in to continue",
    "create a free account",
    "this article is for members",
    "please enable js and disable any ad blocker",
)
_SKIP_CONTAINERS = frozenset({"script", "style", "nav", "aside", "footer", "header", "form", "figure", "noscript"})
_MIN_PARAGRAPH_CHARS = 30
_MIN_BODY_CHARS = 200
_MAX_BODY_CHARS = 20_000


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    """Outcome of one extraction attempt."""

    status: ContentStatus
    body: str = ""
    error: str = ""


class _ParagraphExtractor(HTMLParser):
    """Collects text inside <p> tags, ignoring script/nav/boilerplate containers."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[str] = []
        self._skip_depth = 0
        self._in_paragraph = False
        self._current: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_CONTAINERS:
            self._skip_depth += 1
        elif tag == "p" and self._skip_depth == 0:
            self._in_paragraph = True
            self._current = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_CONTAINERS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag == "p" and self._in_paragraph:
            text = " ".join("".join(self._current).split())
            if len(text) >= _MIN_PARAGRAPH_CHARS:
                self.paragraphs.append(text)
            self._in_paragraph = False

    def handle_data(self, data: str) -> None:
        if self._in_paragraph and self._skip_depth == 0:
            self._current.append(data)


def extract_paragraph_text(html: str) -> str:
    """Readability-lite: join substantial <p> paragraphs. Pure and testable."""
    parser = _ParagraphExtractor()
    parser.feed(html)
    return "\n\n".join(parser.paragraphs)[:_MAX_BODY_CHARS]


def _looks_paywalled(html: str) -> bool:
    lowered = html.lower()
    return any(marker in lowered for marker in _PAYWALL_MARKERS)


class ArticleExtractor:
    """Robots-gated fetch + text extraction for one article URL."""

    def __init__(self, *, fetcher: HttpFetcher, robots: RobotsGate) -> None:
        self._fetcher = fetcher
        self._robots = robots

    async def extract(self, url: str) -> ExtractionResult:
        if not url.startswith(("http://", "https://")):
            return ExtractionResult(status=ContentStatus.UNSUPPORTED, error="non-http url")
        try:
            if not await self._robots.allowed(url):
                return ExtractionResult(status=ContentStatus.SKIPPED_ROBOTS, error="disallowed by robots.txt")
            result = await self._fetcher.get(url)
        except Exception as exc:  # noqa: BLE001 — network failure is a recorded outcome, not a crash
            return ExtractionResult(status=ContentStatus.FAILED, error=str(exc)[:500])

        if result.status_code in _PAYWALL_STATUS:
            return ExtractionResult(status=ContentStatus.SKIPPED_PAYWALL, error=f"HTTP {result.status_code}")
        if result.status_code != 200:
            return ExtractionResult(status=ContentStatus.FAILED, error=f"HTTP {result.status_code}")
        if result.truncated:
            return ExtractionResult(status=ContentStatus.TOO_LARGE, error="response exceeded size cap")
        if "html" not in result.content_type.lower():
            return ExtractionResult(status=ContentStatus.UNSUPPORTED, error=f"content-type {result.content_type}")

        body = extract_paragraph_text(result.text)
        if len(body) < _MIN_BODY_CHARS:
            if _looks_paywalled(result.text):
                return ExtractionResult(status=ContentStatus.SKIPPED_PAYWALL, error="paywall marker detected")
            return ExtractionResult(status=ContentStatus.FAILED, error="no extractable article text")
        return ExtractionResult(status=ContentStatus.EXTRACTED, body=body)
