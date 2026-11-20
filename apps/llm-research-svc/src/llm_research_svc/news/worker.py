"""Scheduled news ingestion worker.

One ``run_once`` = one incremental cycle:

1. Fetch every configured index source (bounded retries, fail-soft per source).
2. Insert drafts — the store's ``UNIQUE(dedup_key)`` makes this idempotent, so
   overlapping cycles / re-polls can never double-ingest.
3. Map newly-inserted articles to assets (title + source tags at this stage).
4. Extract a bounded number of pending article bodies from the original
   publishers (robots-gated), then re-map with body text for extra edges.

Every stage is metered; a total cycle failure increments the error tick and
never kills the loop.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from llm_research_svc.news.clustering import find_cluster
from llm_research_svc.news.extractor import ArticleExtractor
from llm_research_svc.news.mapping import AssetMapper
from llm_research_svc.news.models import ContentStatus, NewsItemDraft
from llm_research_svc.news.observability import (
    news_articles_ingested_total,
    news_asset_mappings_total,
    news_content_fetch_total,
    news_duplicates_total,
    news_ingest_ticks_total,
    news_source_errors_total,
)
from llm_research_svc.news.sources import NewsSource
from llm_research_svc.news.store import PostgresNewsStore
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

_FETCH_RETRIES = 2
_RETRY_BACKOFF_S = 3.0


@dataclass
class IngestStats:
    """Per-cycle counters (returned for tests / logging)."""

    fetched: int = 0
    inserted: int = 0
    duplicates: int = 0
    source_errors: int = 0
    bodies_extracted: int = 0
    bodies_failed: int = 0


class NewsIngestWorker:
    """Composes sources, store, mapper and extractor into one polling cycle."""

    def __init__(
        self,
        *,
        sources: list[NewsSource],
        store: PostgresNewsStore,
        mapper: AssetMapper,
        extractor: ArticleExtractor | None,
        content_max_per_cycle: int = 8,
    ) -> None:
        self._sources = sources
        self._store = store
        self._mapper = mapper
        self._extractor = extractor
        self._content_max = content_max_per_cycle
        self._cluster_candidates: list[tuple[str, str]] = []

    async def run_once(self) -> IngestStats:
        stats = IngestStats()
        try:
            # Cluster candidates loaded once per cycle; new articles are
            # appended so same-story items within one cycle cluster together.
            self._cluster_candidates = [
                (str(r["cluster_id"]), str(r["title"])) for r in await self._store.recent_cluster_candidates()
            ]
            for source in self._sources:
                await self._ingest_source(source, stats)
            if self._extractor is not None:
                await self._extract_pending(stats)
            news_ingest_ticks_total.labels(status="ok").inc()
        except Exception:
            news_ingest_ticks_total.labels(status="error").inc()
            logger.exception("news_ingest_cycle_failed")
            raise
        logger.info(
            "news_ingest_cycle_complete",
            fetched=stats.fetched,
            inserted=stats.inserted,
            duplicates=stats.duplicates,
            source_errors=stats.source_errors,
            bodies_extracted=stats.bodies_extracted,
            bodies_failed=stats.bodies_failed,
        )
        return stats

    async def _ingest_source(self, source: NewsSource, stats: IngestStats) -> None:
        drafts = await self._fetch_with_retries(source, stats)
        stats.fetched += len(drafts)
        for draft in drafts:
            try:
                await self._ingest_draft(source.name, draft, stats)
            except Exception as exc:  # noqa: BLE001 — one bad article must not kill the cycle
                logger.warning("news_article_ingest_failed", url=draft.canonical_url, error=str(exc))

    async def _fetch_with_retries(self, source: NewsSource, stats: IngestStats) -> list[NewsItemDraft]:
        for attempt in range(_FETCH_RETRIES + 1):
            try:
                return await source.fetch_index()
            except Exception as exc:  # noqa: BLE001 — a dead source must not kill the cycle
                logger.warning("news_source_fetch_failed", source=source.name, attempt=attempt, error=str(exc))
                if attempt < _FETCH_RETRIES:
                    await asyncio.sleep(_RETRY_BACKOFF_S * (attempt + 1))
        news_source_errors_total.labels(source=source.name).inc()
        stats.source_errors += 1
        return []

    async def _ingest_draft(self, source_name: str, draft: NewsItemDraft, stats: IngestStats) -> None:
        article_id = await self._store.insert_article(draft)
        if article_id is None:
            news_duplicates_total.labels(source=source_name).inc()
            stats.duplicates += 1
            return
        news_articles_ingested_total.labels(source=source_name).inc()
        stats.inserted += 1
        # Same story via a different URL joins the existing event cluster.
        cluster_id = find_cluster(draft.title, self._cluster_candidates) or article_id
        await self._store.set_cluster(article_id, cluster_id)
        self._cluster_candidates.append((cluster_id, draft.title))
        mappings = self._mapper.map_article(title=draft.title, body=draft.summary, raw_tags=draft.raw_tags)
        await self._store.add_article_assets(article_id, mappings)
        for mapping in mappings:
            news_asset_mappings_total.labels(relevance=mapping.relevance.value).inc()

    async def _extract_pending(self, stats: IngestStats) -> None:
        assert self._extractor is not None
        pending = await self._store.pending_content(limit=self._content_max)
        for row in pending:
            article_id = str(row["article_id"])
            url = str(row["canonical_url"])
            try:
                result = await self._extractor.extract(url)
            except Exception as exc:  # noqa: BLE001 — extraction is best-effort
                logger.warning("news_content_extract_crashed", url=url, error=str(exc))
                result = None
            if result is None:
                status, body, error = ContentStatus.FAILED, "", "extractor crashed"
            else:
                status, body, error = result.status, result.body, result.error
            await self._store.set_content(
                article_id, status=status, body=body, error=error, fetched_at=get_clock().now()
            )
            news_content_fetch_total.labels(status=status.value).inc()
            if status is ContentStatus.EXTRACTED:
                stats.bodies_extracted += 1
                # Body text can surface additional asset mentions.
                title = str(row.get("title", ""))
                mappings = self._mapper.map_article(title=title, body=body, raw_tags=[])
                await self._store.add_article_assets(article_id, mappings)
            else:
                stats.bodies_failed += 1
