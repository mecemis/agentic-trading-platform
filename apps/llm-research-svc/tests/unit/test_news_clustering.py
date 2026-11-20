"""Event clustering tests — similarity rules + worker cluster assignment."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from llm_research_svc.news.clustering import find_cluster, title_similarity, title_tokens
from llm_research_svc.news.mapping import AssetMapper
from llm_research_svc.news.models import AssetMapping, NewsItemDraft, PublishedAtPrecision
from llm_research_svc.news.worker import NewsIngestWorker

NOW = datetime(2026, 7, 6, 12, 0, tzinfo=UTC)


def draft(url: str, title: str) -> NewsItemDraft:
    return NewsItemDraft(
        title=title,
        canonical_url=url,
        publisher="X",
        published_at=NOW,
        published_at_precision=PublishedAtPrecision.MINUTE,
        source="finviz",
    )


class FakeStore:
    def __init__(self) -> None:
        self.articles: dict[str, dict[str, Any]] = {}

    async def insert_article(self, d: NewsItemDraft) -> str | None:
        article_id = str(uuid.uuid4())
        self.articles[article_id] = {"title": d.title, "cluster_id": article_id}
        return article_id

    async def add_article_assets(self, article_id: str, mappings: list[AssetMapping]) -> None:
        pass

    async def recent_cluster_candidates(self, *, within_hours: int = 72, limit: int = 400):
        return []  # empty DB at cycle start; in-cycle candidates accumulate in the worker

    async def set_cluster(self, article_id: str, cluster_id: str) -> None:
        self.articles[article_id]["cluster_id"] = cluster_id


@dataclass
class FakeSource:
    name: str = "finviz"
    drafts: list[NewsItemDraft] = field(default_factory=list)

    async def fetch_index(self) -> list[NewsItemDraft]:
        return self.drafts


def make_worker(store: FakeStore, source: FakeSource, _extractor: None) -> NewsIngestWorker:
    return NewsIngestWorker(
        sources=[source],
        store=store,  # type: ignore[arg-type]
        mapper=AssetMapper(universe=["BTC-USDT"]),
        extractor=None,
    )


@pytest.mark.unit
class TestSimilarity:
    def test_same_story_different_wording_matches(self) -> None:
        a = title_tokens("Michael Saylor's Strategy dramatically ups pace of bitcoin sales, raising $216 million")
        b = title_tokens("Strategy sells 3,588 Bitcoin for $216M to fund dividends — Saylor ups sales pace")
        assert title_similarity(a, b) > 0.3  # related but reworded

    def test_identical_titles_score_one(self) -> None:
        t = title_tokens("Bitcoin ETF sees record inflows")
        assert title_similarity(t, t) == 1.0

    def test_unrelated_titles_score_low(self) -> None:
        a = title_tokens("Bitcoin ETF sees record inflows")
        b = title_tokens("Solana validator client update ships")
        assert title_similarity(a, b) < 0.2

    def test_empty_title_never_matches(self) -> None:
        assert title_similarity(title_tokens(""), title_tokens("Bitcoin rallies")) == 0.0

    def test_find_cluster_picks_best_above_threshold(self) -> None:
        candidates = [
            ("c1", "Solana validator client update ships"),
            ("c2", "Bitcoin ETF sees record inflows this week"),
        ]
        assert find_cluster("Bitcoin ETF sees record inflows", candidates) == "c2"
        assert find_cluster("Fed leaves rates unchanged", candidates) is None


@pytest.mark.unit
class TestWorkerClustering:
    async def test_same_story_across_sources_shares_cluster(self) -> None:
        store = FakeStore()
        source = FakeSource(
            drafts=[
                draft("https://pub-a.example/etf", title="Bitcoin ETF sees record inflows this week"),
                draft("https://pub-b.example/etf-story", title="Bitcoin ETF sees record inflows"),
            ]
        )
        await make_worker(store, source, None).run_once()
        clusters = {a["cluster_id"] for a in store.articles.values()}
        assert len(store.articles) == 2
        assert len(clusters) == 1  # both joined one cluster

    async def test_novel_story_starts_its_own_cluster(self) -> None:
        store = FakeStore()
        source = FakeSource(
            drafts=[
                draft("https://pub-a.example/etf", title="Bitcoin ETF sees record inflows"),
                draft("https://pub-b.example/sol", title="Solana validator client update ships"),
            ]
        )
        await make_worker(store, source, None).run_once()
        clusters = {a["cluster_id"] for a in store.articles.values()}
        assert len(clusters) == 2
        for aid, a in store.articles.items():
            if "Solana" in a["title"]:
                assert a["cluster_id"] == aid  # own id = cluster leader
