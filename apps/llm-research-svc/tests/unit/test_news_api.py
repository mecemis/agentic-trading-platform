"""News API endpoint tests — router mounted standalone with a fake store."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from llm_research_svc.news.api import NewsApiContext, init_news_api, router

ARTICLE_ID = str(uuid.uuid4())
ANALYSIS_ID = str(uuid.uuid4())


class FakeStore:
    """Read/queue surface of PostgresNewsStore."""

    def __init__(self) -> None:
        self.articles = {
            ARTICLE_ID: {
                "article_id": ARTICLE_ID,
                "title": "Bitcoin rallies",
                "assets": [],
                "analyses": [],
            }
        }
        self.analyses = {ANALYSIS_ID: {"analysis_id": ANALYSIS_ID, "article_id": ARTICLE_ID, "status": "queued"}}
        self.list_calls: list[dict[str, Any]] = []

    async def list_articles(self, *, asset: str | None, include_broad: bool, limit: int, before: datetime | None):
        self.list_calls.append({"asset": asset, "include_broad": include_broad, "limit": limit, "before": before})
        return [{"article_id": ARTICLE_ID, "title": "Bitcoin rallies"}]

    async def get_article(self, article_id: str):
        return self.articles.get(article_id)

    async def queue_analysis(
        self,
        article_id: str,
        *,
        requested_by: str,
        backend: str | None = None,
        model: str | None = None,
        prompt_version: str = "",
    ):
        if article_id not in self.articles:
            return None
        self.last_queue_backend = backend
        self.last_queue_model = model
        self.last_queue_prompt_version = prompt_version
        # Mirrors the real store: the queue response carries the FULL analysis
        # shape (the dashboard seeds its cache with it; partial payloads with
        # a missing `result` key crashed the modal render guard).
        return {
            "analysis_id": ANALYSIS_ID,
            "article_id": article_id,
            "status": "queued",
            "requested_by": requested_by,
            "requested_at": "2026-07-07T06:00:00+00:00",
            "started_at": None,
            "completed_at": None,
            "model_id": "",
            "prompt_version": prompt_version,
            "result": None,
            "error": "",
            "attempts": 0,
            "backend": backend,
        }

    async def get_analysis(self, analysis_id: str):
        return self.analyses.get(analysis_id)

    async def cancel_analysis(self, analysis_id: str):
        row = self.analyses.get(analysis_id)
        if row is None or row["status"] not in ("queued", "running"):
            return None
        cancelled = {**row, "status": "cancelled", "error": "cancelled by operator"}
        self.analyses[analysis_id] = cancelled
        return cancelled

    async def status_summary(self):
        return {"total": 1, "analyses": {"queued": 1}}

    async def submit_mapping_feedback(self, article_id: str, *, asset: str, verdict, note: str, submitted_by: str):
        if article_id not in self.articles or asset != "BTC":
            return None
        return {
            "feedback_id": str(uuid.uuid4()),
            "article_id": article_id,
            "target": "mapping",
            "asset": asset,
            "verdict": verdict.value,
            "note": note,
            "submitted_by": submitted_by,
        }

    async def submit_analysis_feedback(self, analysis_id: str, *, verdict, note: str, submitted_by: str):
        if analysis_id not in self.analyses:
            return None
        return {
            "feedback_id": str(uuid.uuid4()),
            "target": "analysis",
            "analysis_id": analysis_id,
            "verdict": verdict.value,
            "note": note,
            "submitted_by": submitted_by,
        }

    async def list_feedback(self, *, limit: int):
        return []

    async def publisher_stats(self):
        return [
            {
                "publisher": "CoinDesk",
                "articles": 10,
                "extracted": 6,
                "mapping_feedback": 2,
                "mapping_incorrect": 1,
                "scored_calls": 3,
                "hit_rate": 0.67,
                "mean_brier": 0.2,
            }
        ]

    async def calibration_summary(self):
        return {
            "overall": {"total": 2, "scored": 1, "mean_confidence": 0.8, "hit_rate": 1.0, "mean_brier": 0.04},
            "by_horizon": [],
            "by_direction": [],
            "operator_agreement": {"with_verdict": 0, "operator_market_agreement": None},
            "unscoreable": {"non_directional": 1},
        }


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    init_news_api(
        NewsApiContext(
            store=FakeStore(),
            analysis_available=True,
            max_limit=100,
            allowed_backends=("ollama", "cli"),
            analysis_prompt_version="news-v1",
        )  # type: ignore[arg-type]
    )
    return TestClient(app)


@pytest.fixture
def store(client: TestClient) -> FakeStore:
    from llm_research_svc.news import api as news_api

    assert news_api._ctx is not None  # noqa: SLF001 — test asserts wiring
    return news_api._ctx.store  # type: ignore[return-value]  # noqa: SLF001


@pytest.mark.unit
class TestListArticles:
    def test_symbol_is_reduced_to_base_asset(self, client: TestClient, store: FakeStore) -> None:
        resp = client.get("/news/articles", params={"symbol": "BTC-USDT", "include_broad": "false"})
        assert resp.status_code == 200
        assert store.list_calls[-1]["asset"] == "BTC"
        assert store.list_calls[-1]["include_broad"] is False

    def test_limit_is_capped(self, client: TestClient, store: FakeStore) -> None:
        client.get("/news/articles", params={"limit": 5000})
        assert store.list_calls[-1]["limit"] == 100

    def test_no_symbol_lists_all(self, client: TestClient, store: FakeStore) -> None:
        resp = client.get("/news/articles")
        assert resp.status_code == 200
        assert store.list_calls[-1]["asset"] is None


@pytest.mark.unit
class TestArticleDetail:
    def test_found(self, client: TestClient) -> None:
        resp = client.get(f"/news/articles/{ARTICLE_ID}")
        assert resp.status_code == 200
        assert resp.json()["title"] == "Bitcoin rallies"

    def test_missing_is_404(self, client: TestClient) -> None:
        assert client.get(f"/news/articles/{uuid.uuid4()}").status_code == 404

    def test_malformed_id_is_404_not_500(self, client: TestClient) -> None:
        assert client.get("/news/articles/not-a-uuid").status_code == 404


@pytest.mark.unit
class TestAnalyze:
    def test_queues_and_returns_202(self, client: TestClient) -> None:
        resp = client.post(f"/news/articles/{ARTICLE_ID}/analyze", json={"requested_by": "operator"})
        assert resp.status_code == 202
        body = resp.json()
        assert body["status"] == "queued"
        # Contract: the queue response is the full analysis shape. `result`
        # must be an explicit null, never an absent key — the dashboard seeds
        # its analysis cache with this payload.
        assert "result" in body and body["result"] is None
        assert body["error"] == ""

    def test_missing_article_is_404(self, client: TestClient) -> None:
        assert client.post(f"/news/articles/{uuid.uuid4()}/analyze").status_code == 404

    def test_backend_override_is_forwarded_and_echoed(self, client: TestClient) -> None:
        resp = client.post(
            f"/news/articles/{ARTICLE_ID}/analyze",
            json={"requested_by": "operator", "backend": "cli"},
        )
        assert resp.status_code == 202
        assert resp.json()["backend"] == "cli"

    def test_a_model_picked_in_the_article_window_is_queued(self, client: TestClient, store: FakeStore) -> None:
        resp = client.post(f"/news/articles/{ARTICLE_ID}/analyze", json={"backend": "cli", "model": "opus"})

        assert resp.status_code == 202
        assert (store.last_queue_backend, store.last_queue_model) == ("cli", "opus")

    def test_turkish_request_queues_the_tr_prompt_version(self, client: TestClient, store: FakeStore) -> None:
        # i18n P2: the queue row's prompt_version is the language carrier —
        # the async worker reads the requested language back from it.
        resp = client.post(f"/news/articles/{ARTICLE_ID}/analyze", json={"language": "tr"})
        assert resp.status_code == 202
        assert store.last_queue_prompt_version == "news-v1-tr"

    def test_english_default_queues_the_bare_prompt_version(self, client: TestClient, store: FakeStore) -> None:
        resp = client.post(f"/news/articles/{ARTICLE_ID}/analyze", json={})
        assert resp.status_code == 202
        assert store.last_queue_prompt_version == "news-v1"

    def test_unavailable_backend_is_422(self, client: TestClient) -> None:
        resp = client.post(
            f"/news/articles/{ARTICLE_ID}/analyze",
            json={"backend": "does-not-exist"},
        )
        assert resp.status_code == 422
        assert "not available" in resp.json()["detail"]

    def test_unavailable_backend_is_503(self) -> None:
        app = FastAPI()
        app.include_router(router)
        init_news_api(NewsApiContext(store=FakeStore(), analysis_available=False))  # type: ignore[arg-type]
        resp = TestClient(app).post(f"/news/articles/{ARTICLE_ID}/analyze")
        assert resp.status_code == 503

    def test_get_analysis(self, client: TestClient) -> None:
        resp = client.get(f"/news/analyses/{ANALYSIS_ID}")
        assert resp.status_code == 200
        assert resp.json()["status"] == "queued"

    def test_cancel_queued_analysis(self, client: TestClient) -> None:
        resp = client.post(f"/news/analyses/{ANALYSIS_ID}/cancel")
        assert resp.status_code == 200
        assert resp.json()["status"] == "cancelled"

    def test_cancel_unknown_analysis_is_404(self, client: TestClient) -> None:
        assert client.post(f"/news/analyses/{uuid.uuid4()}/cancel").status_code == 404

    def test_cancel_terminal_analysis_is_409(self, client: TestClient) -> None:
        client.post(f"/news/analyses/{ANALYSIS_ID}/cancel")  # first cancel → terminal
        resp = client.post(f"/news/analyses/{ANALYSIS_ID}/cancel")
        assert resp.status_code == 409
        assert "cancelled" in resp.json()["detail"]


@pytest.mark.unit
class TestFeedback:
    def test_mapping_feedback_recorded(self, client: TestClient) -> None:
        resp = client.post(
            f"/news/articles/{ARTICLE_ID}/assets/BTC/feedback",
            json={"verdict": "incorrect", "note": "actually about the miner stock"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["verdict"] == "incorrect"
        assert body["asset"] == "BTC"

    def test_mapping_feedback_unknown_edge_is_404(self, client: TestClient) -> None:
        resp = client.post(f"/news/articles/{ARTICLE_ID}/assets/ETH/feedback", json={"verdict": "correct"})
        assert resp.status_code == 404

    def test_mapping_feedback_invalid_verdict_is_422(self, client: TestClient) -> None:
        resp = client.post(f"/news/articles/{ARTICLE_ID}/assets/BTC/feedback", json={"verdict": "meh"})
        assert resp.status_code == 422

    def test_analysis_feedback_recorded(self, client: TestClient) -> None:
        resp = client.post(f"/news/analyses/{ANALYSIS_ID}/feedback", json={"verdict": "correct"})
        assert resp.status_code == 200
        assert resp.json()["verdict"] == "correct"

    def test_analysis_feedback_unknown_is_404(self, client: TestClient) -> None:
        resp = client.post(f"/news/analyses/{uuid.uuid4()}/feedback", json={"verdict": "correct"})
        assert resp.status_code == 404

    def test_list_feedback(self, client: TestClient) -> None:
        resp = client.get("/news/feedback")
        assert resp.status_code == 200
        assert resp.json() == {"feedback": [], "count": 0}


@pytest.mark.unit
class TestPublishers:
    def test_reliability_readout(self, client: TestClient) -> None:
        resp = client.get("/news/publishers")
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 1
        assert body["publishers"][0]["publisher"] == "CoinDesk"
        assert body["publishers"][0]["mapping_incorrect"] == 1


@pytest.mark.unit
class TestCalibration:
    def test_summary_readout(self, client: TestClient) -> None:
        resp = client.get("/news/calibration")
        assert resp.status_code == 200
        body = resp.json()
        assert body["overall"]["scored"] == 1
        assert body["unscoreable"] == {"non_directional": 1}


@pytest.mark.unit
class TestStatus:
    def test_reports_summary_and_availability(self, client: TestClient) -> None:
        resp = client.get("/news/status")
        assert resp.status_code == 200
        body = resp.json()
        assert body["analysis_available"] is True
        assert body["analyses"] == {"queued": 1}
