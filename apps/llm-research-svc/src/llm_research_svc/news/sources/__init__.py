"""News index sources.

A :class:`NewsSource` yields normalized :class:`~llm_research_svc.news.models.NewsItemDraft`
items from an external index (Finviz in v1). Adding a source = implementing the
protocol and appending it to the worker's source list — the ingest worker,
dedup, mapping and extraction pipeline are source-agnostic.
"""

from __future__ import annotations

from typing import Protocol

from llm_research_svc.news.models import NewsItemDraft


class NewsSource(Protocol):
    """A source of article drafts from a news index."""

    name: str

    async def fetch_index(self) -> list[NewsItemDraft]:
        """Return the source's current article listing (may raise; the worker is fail-soft)."""
        ...


__all__ = ["NewsSource"]
