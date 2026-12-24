"""News synthesis tests: schema, prompt, synthesizer, API contract.

No network / no DB — a MockLLMClient drives the synthesizer and a fake store
stands in for PostgresNewsStore, mirroring test_news_api's approach.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from llm_research_svc.news.api import NewsApiContext, init_news_api, router
from llm_research_svc.news.models import RESEARCH_DISCLAIMER
from llm_research_svc.news.synthesis import (
    NewsSynthesizer,
    build_synthesis_prompt,
    synthesis_json_schema,
)
from platform_llm.base import LLMClient, MockLLMClient

NOW = datetime.now(tz=UTC)

SYNTH_RESPONSE: dict[str, Any] = {
    "summary": "ETF inflows dominate the tape; regulatory noise is secondary.",
    "direction": "bullish",
    "confidence": 0.64,
    "key_drivers": ["Record ETF inflows", "Exchange outflows accelerating"],
    "risk_events": ["FOMC decision on Wednesday"],
    "discounted": ["Metaplanet story repeats last week's news"],
}


def _article(
    title: str,
    *,
    hours_ago: float,
    cluster: str = "",
    cluster_size: int = 1,
    relevance: str = "direct",
) -> dict[str, Any]:
    article_id = f"id-{title[:12]}"
    return {
        "article_id": article_id,
        "title": title,
        "publisher": "CoinDesk",
        "published_at": NOW - timedelta(hours=hours_ago),
        "relevance": relevance,
        "cluster_id": cluster or article_id,
        "cluster_size": cluster_size,
    }


def _completed_row(title: str, *, direction: str = "bullish") -> dict[str, Any]:
    return {
        "article_id": "id-x",
        "title": title,
        "publisher": "CoinDesk",
        "published_at": NOW - timedelta(hours=2),
        "relevance": "direct",
        "analysis_id": "an-1",
        "result": {
            "primary_assets": [
                {
                    "symbol": "BTC",
                    "direction": direction,
                    "confidence": 0.7,
                    "impact_horizon": "days_1_3",
                    "reasoning": "Spot demand exceeds miner issuance.",
                },
                {"symbol": "ETH", "direction": "neutral", "confidence": 0.4, "reasoning": "second-order"},
            ]
        },
    }


def _synthesizer(response: dict[str, Any]) -> tuple[NewsSynthesizer, MockLLMClient]:
    llm = MockLLMClient(responses=[response])

    async def resolver(requested: str | None, requested_model: str | None = None) -> tuple[LLMClient, str, str]:
        return llm, requested_model or "mock-model", requested or "ollama"

    return NewsSynthesizer(resolve_backend=resolver), llm


# --- schema ------------------------------------------------------------------


def test_schema_forces_at_least_one_key_driver() -> None:
    schema = synthesis_json_schema()
    assert "key_drivers" in schema["required"]
    assert schema["properties"]["key_drivers"]["minItems"] == 1


# --- prompt ------------------------------------------------------------------


def test_prompt_dedupes_clusters_and_marks_multi_source_stories() -> None:
    articles = [
        _article("BTC ETF inflows hit record", hours_ago=1, cluster="c1", cluster_size=2),
        _article("Bitcoin ETF sees record inflows", hours_ago=2, cluster="c1", cluster_size=2),
        _article("Miner outflows slow", hours_ago=5),
    ]

    prompt = build_synthesis_prompt(asset="BTC", articles=articles, completed=[], window_hours=48, now=NOW)

    assert "BTC ETF inflows hit record [reported by 2 sources]" in prompt
    assert "Bitcoin ETF sees record inflows" not in prompt  # same cluster → one line
    assert "Miner outflows slow" in prompt
    assert "2 distinct stories" in prompt


def test_prompt_includes_prior_reads_for_the_asset_only() -> None:
    prompt = build_synthesis_prompt(
        asset="BTC",
        articles=[_article("BTC ETF inflows hit record", hours_ago=1)],
        completed=[_completed_row("BTC ETF inflows hit record")],
        window_hours=48,
        now=NOW,
    )

    assert "PRIOR PER-ARTICLE AI READS for this asset" in prompt
    assert "bullish (confidence 0.7, horizon days_1_3)" in prompt
    assert "second-order" not in prompt  # the ETH impact must not leak in


def test_prompt_degrades_without_prior_reads() -> None:
    prompt = build_synthesis_prompt(
        asset="BTC", articles=[_article("A", hours_ago=1)], completed=[], window_hours=24, now=NOW
    )
    assert "PRIOR PER-ARTICLE AI READS: none completed yet." in prompt


# --- synthesizer ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_synthesize_validates_and_forces_disclaimer() -> None:
    synthesizer, llm = _synthesizer({**SYNTH_RESPONSE, "disclaimer": "model tried to remove this"})

    synthesis, meta = await synthesizer.synthesize(
        asset="BTC",
        articles=[_article("BTC ETF inflows hit record", hours_ago=1)],
        completed=[],
        window_hours=48,
        now=NOW,
        requested_backend=None,
    )

    assert synthesis.direction.value == "bullish"
    assert synthesis.disclaimer == RESEARCH_DISCLAIMER
    assert meta["backend"] == "ollama"
    assert meta["prompt_version"].startswith("news-synthesis")
    assert llm.calls[0]["tool_name"] == "synthesize_asset_news"


@pytest.mark.asyncio
async def test_synthesize_turkish_localizes_system_and_prompt_version() -> None:
    # i18n P2: TR request → Turkish directive in the system prompt and a
    # -tr prompt_version (segments cache + calibration).
    synthesizer, llm = _synthesizer(dict(SYNTH_RESPONSE))

    _, meta = await synthesizer.synthesize(
        asset="BTC",
        articles=[_article("BTC ETF inflows hit record", hours_ago=1)],
        completed=[],
        window_hours=48,
        now=NOW,
        language="tr",
    )

    assert "TURKISH" in llm.calls[0]["system"]
    assert meta["prompt_version"] == "news-synthesis-v1-tr"


# --- API -------------------------------------------------------------------------


class FakeSynthStore:
    """The store surface the synthesis endpoint touches."""

    def __init__(self, articles: list[dict[str, Any]], completed: list[dict[str, Any]]) -> None:
        self.articles = articles
        self.completed = completed

    async def list_articles(
        self, *, asset: str | None, include_broad: bool, limit: int, before: datetime | None
    ) -> list[dict[str, Any]]:
        return self.articles[:limit]

    async def list_completed_analyses(self, *, asset: str, limit: int, since: datetime) -> list[dict[str, Any]]:
        return self.completed[:limit]


def _client(
    *,
    articles: list[dict[str, Any]],
    completed: list[dict[str, Any]] | None = None,
    synthesizer: NewsSynthesizer | None,
    backends: tuple[str, ...] = ("ollama", "cli"),
) -> TestClient:
    ctx = NewsApiContext(
        store=FakeSynthStore(articles, completed or []),  # type: ignore[arg-type]
        analysis_available=synthesizer is not None,
        allowed_backends=backends,
        synthesizer=synthesizer,
        default_backend="ollama",
    )
    init_news_api(ctx)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_synthesis_happy_path() -> None:
    articles = [
        _article("BTC ETF inflows hit record", hours_ago=1),
        _article("Old story", hours_ago=100),  # outside the 48h window
    ]
    client = _client(articles=articles, completed=[_completed_row("x")], synthesizer=_synthesizer(SYNTH_RESPONSE)[0])

    resp = client.post("/news/synthesis/BTC-USDT")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "news_synthesis"
    assert body["asset"] == "BTC"
    assert body["symbol"] == "BTC-USDT"
    assert body["article_count"] == 1  # the stale article is filtered out
    assert body["analyzed_count"] == 1
    assert body["analysis"]["direction"] == "bullish"
    assert body["analysis"]["disclaimer"] == RESEARCH_DISCLAIMER
    assert body["backend"] == "ollama"


def test_synthesis_404_when_window_is_empty() -> None:
    client = _client(articles=[_article("Old", hours_ago=100)], synthesizer=_synthesizer(SYNTH_RESPONSE)[0])

    resp = client.post("/news/synthesis/BTC-USDT", json={"window_hours": 48})

    assert resp.status_code == 404
    assert "48h" in resp.json()["detail"]


def test_synthesis_respects_narrow_window_param() -> None:
    client = _client(articles=[_article("Fresh-ish", hours_ago=10)], synthesizer=_synthesizer(SYNTH_RESPONSE)[0])

    assert client.post("/news/synthesis/BTC-USDT", json={"window_hours": 4}).status_code == 404


def test_synthesis_422_on_unavailable_backend() -> None:
    client = _client(articles=[_article("A", hours_ago=1)], synthesizer=_synthesizer(SYNTH_RESPONSE)[0])
    assert client.post("/news/synthesis/BTC-USDT", json={"backend": "gpt5"}).status_code == 422


def test_synthesis_503_without_synthesizer() -> None:
    client = _client(articles=[_article("A", hours_ago=1)], synthesizer=None)
    assert client.post("/news/synthesis/BTC-USDT").status_code == 503


def test_synthesis_502_on_malformed_llm_output() -> None:
    client = _client(articles=[_article("A", hours_ago=1)], synthesizer=_synthesizer({"summary": "broken"})[0])

    resp = client.post("/news/synthesis/BTC-USDT")

    assert resp.status_code == 502
    assert "re-run" in resp.json()["detail"]


def test_a_model_picked_in_the_news_summary_window_is_the_one_called() -> None:
    synthesizer, llm = _synthesizer(SYNTH_RESPONSE)
    articles = [_article("BTC ETF inflows hit record", hours_ago=1)]
    client = _client(articles=articles, completed=[_completed_row("x")], synthesizer=synthesizer)

    resp = client.post("/news/synthesis/BTC-USDT", json={"backend": "cli", "model": "picked"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["model"] == llm.calls[0]["model"] == "picked"
