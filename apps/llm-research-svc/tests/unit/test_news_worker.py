"""Ingest worker tests — idempotent dedup, fail-soft sources, content pass."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from llm_research_svc.news.extractor import ExtractionResult
from llm_research_svc.news.mapping import AssetMapper
from llm_research_svc.news.models import AssetMapping, ContentStatus, NewsItemDraft, PublishedAtPrecision
from llm_research_svc.news.worker import NewsIngestWorker

NOW = datetime(2026, 7, 6, 12, 0, tzinfo=UTC)


def draft(url: str, title: str = "Bitcoin rallies", tags: list[str] | None = None) -> NewsItemDraft:
    return NewsItemDraft(
        title=title,
        canonical_url=url,
        publisher="CoinDesk",
        published_at=NOW,
        published_at_precision=PublishedAtPrecision.MINUTE,
        source="finviz",
        source_url="https://finviz.com/news?v=5",
        raw_tags=tags or [],
    )


class FakeStore:
    """In-memory stand-in for PostgresNewsStore (dedup by dedup_key)."""

    def __init__(self) -> None:
        self.articles: dict[str, dict[str, Any]] = {}
        self.assets: dict[str, list[AssetMapping]] = {}

    async def insert_article(self, d: NewsItemDraft) -> str | None:
        if any(a["dedup_key"] == d.dedup_key for a in self.articles.values()):
            return None
        article_id = str(uuid.uuid4())
        self.articles[article_id] = {
            "dedup_key": d.dedup_key,
            "canonical_url": d.canonical_url,
            "title": d.title,
            "content_status": ContentStatus.PENDING.value,
            "body": "",
        }
        return article_id

    async def add_article_assets(self, article_id: str, mappings: list[AssetMapping]) -> None:
        self.assets.setdefault(article_id, []).extend(mappings)

    async def recent_cluster_candidates(self, *, within_hours: int = 72, limit: int = 400):
        return [{"cluster_id": a.get("cluster_id", aid), "title": a["title"]} for aid, a in self.articles.items()]

    async def set_cluster(self, article_id: str, cluster_id: str) -> None:
        self.articles[article_id]["cluster_id"] = cluster_id

    async def pending_content(self, *, limit: int) -> list[dict[str, Any]]:
        rows = [
            {"article_id": aid, "canonical_url": a["canonical_url"], "title": a["title"]}
            for aid, a in self.articles.items()
            if a["content_status"] == ContentStatus.PENDING.value
        ]
        return rows[:limit]

    async def set_content(
        self, article_id: str, *, status: ContentStatus, body: str, error: str, fetched_at: Any
    ) -> None:
        self.articles[article_id]["content_status"] = status.value
        self.articles[article_id]["body"] = body


@dataclass
class FakeSource:
    name: str = "finviz"
    drafts: list[NewsItemDraft] = field(default_factory=list)
    fail: bool = False

    async def fetch_index(self) -> list[NewsItemDraft]:
        if self.fail:
            raise ConnectionError("index down")
        return self.drafts


@dataclass
class FakeExtractor:
    result: ExtractionResult = field(
        default_factory=lambda: ExtractionResult(status=ContentStatus.EXTRACTED, body="Ethereum upgrade shipped. " * 20)
    )
    calls: list[str] = field(default_factory=list)

    async def extract(self, url: str) -> ExtractionResult:
        self.calls.append(url)
        return self.result


def make_worker(store: FakeStore, source: FakeSource, extractor: FakeExtractor | None) -> NewsIngestWorker:
    return NewsIngestWorker(
        sources=[source],
        store=store,  # type: ignore[arg-type] — duck-typed fake
        mapper=AssetMapper(universe=["BTC-USDT", "ETH-USDT"]),
        extractor=extractor,  # type: ignore[arg-type]
        content_max_per_cycle=5,
    )


@pytest.mark.unit
class TestIngestCycle:
    async def test_inserts_new_articles_and_maps_assets(self) -> None:
        store = FakeStore()
        source = FakeSource(drafts=[draft("https://pub.example/a", tags=["BTCUSD"])])
        stats = await make_worker(store, source, None).run_once()
        assert stats.inserted == 1
        assert stats.duplicates == 0
        (mappings,) = store.assets.values()
        assert any(m.asset == "BTC" and m.symbol == "BTC-USDT" for m in mappings)

    async def test_source_summary_feeds_asset_mapping_at_ingest(self) -> None:
        store = FakeStore()
        rss_draft = NewsItemDraft(
            title="Daily digest",
            canonical_url="https://pub.example/digest",
            publisher="Example Wire",
            published_at=NOW,
            published_at_precision=PublishedAtPrecision.MINUTE,
            source="rss",
            summary="Ethereum staking yields compress further.",
        )
        source = FakeSource(name="rss:feed.example", drafts=[rss_draft])
        await make_worker(store, source, None).run_once()
        (mappings,) = store.assets.values()
        assert any(m.asset == "ETH" for m in mappings)

    async def test_second_cycle_is_idempotent(self) -> None:
        store = FakeStore()
        source = FakeSource(drafts=[draft("https://pub.example/a")])
        worker = make_worker(store, source, None)
        await worker.run_once()
        stats = await worker.run_once()
        assert stats.inserted == 0
        assert stats.duplicates == 1
        assert len(store.articles) == 1

    async def test_source_failure_is_fail_soft(self) -> None:
        store = FakeStore()
        stats = await make_worker(store, FakeSource(fail=True), None).run_once()
        assert stats.source_errors == 1
        assert stats.inserted == 0

    async def test_content_pass_updates_status_and_remaps_from_body(self) -> None:
        store = FakeStore()
        source = FakeSource(drafts=[draft("https://pub.example/a", title="Daily wrap")])
        extractor = FakeExtractor()
        stats = await make_worker(store, source, extractor).run_once()
        assert stats.bodies_extracted == 1
        (article,) = store.articles.values()
        assert article["content_status"] == ContentStatus.EXTRACTED.value
        (mappings,) = store.assets.values()
        assert any(m.asset == "ETH" for m in mappings)  # 'Ethereum' appears in the body

    async def test_failed_extraction_is_recorded_not_raised(self) -> None:
        store = FakeStore()
        source = FakeSource(drafts=[draft("https://pub.example/a")])
        extractor = FakeExtractor(result=ExtractionResult(status=ContentStatus.SKIPPED_PAYWALL, error="HTTP 403"))
        stats = await make_worker(store, source, extractor).run_once()
        assert stats.bodies_failed == 1
        (article,) = store.articles.values()
        assert article["content_status"] == ContentStatus.SKIPPED_PAYWALL.value
