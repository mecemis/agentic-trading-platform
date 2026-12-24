"""AI analysis workflow tests — strict validation, forced disclaimer, lifecycle."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from llm_research_svc.news.analysis import (
    MissingImpactError,
    NewsAnalysisWorker,
    analysis_json_schema,
    build_user_prompt,
    required_impact_assets,
    validate_analysis,
)
from llm_research_svc.news.models import RESEARCH_DISCLAIMER, AnalysisRiskFlag
from platform_llm.base import MockLLMClient
from pydantic import ValidationError

UNIVERSE = ["BTC-USDT", "ETH-USDT"]

VALID_RESULT: dict[str, Any] = {
    "summary": "Exchange announces delisting of a major asset.",
    "article_facts": ["Exchange X will delist asset Y on 2026-08-01."],
    "primary_assets": [
        {
            "symbol": "BTC",
            "relationship": "indirect",
            "direction": "bearish",
            "confidence": 0.4,
            "impact_horizon": "days_1_3",
            "expected_volatility": "medium",
            "reasoning": "Sector-wide sentiment drag is plausible but modest.",
            "supporting_evidence": ["Prior delistings coincided with 2-3% drawdowns."],
            "counterarguments": ["Often already priced in by announcement time."],
            "invalidation_conditions": ["No price reaction within 48h."],
        }
    ],
    "risk_flags": ["already_priced_in"],
    "disclaimer": "model wrote something else here",
}


@pytest.mark.unit
class TestValidateAnalysis:
    def test_valid_payload_passes_and_disclaimer_is_forced(self) -> None:
        analysis = validate_analysis(VALID_RESULT, headline_only=False)
        assert analysis.disclaimer == RESEARCH_DISCLAIMER
        assert analysis.primary_assets[0].symbol == "BTC"

    def test_headline_only_flag_is_appended(self) -> None:
        analysis = validate_analysis(VALID_RESULT, headline_only=True)
        assert AnalysisRiskFlag.HEADLINE_ONLY in analysis.risk_flags

    def test_unknown_fields_are_rejected(self) -> None:
        poisoned = {**VALID_RESULT, "recommended_position_size": 5}
        with pytest.raises(ValidationError):
            validate_analysis(poisoned, headline_only=False)

    def test_out_of_range_confidence_is_rejected(self) -> None:
        bad = {**VALID_RESULT, "primary_assets": [{**VALID_RESULT["primary_assets"][0], "confidence": 1.7}]}
        with pytest.raises(ValidationError):
            validate_analysis(bad, headline_only=False)

    def test_unknown_direction_is_rejected(self) -> None:
        bad = {**VALID_RESULT, "primary_assets": [{**VALID_RESULT["primary_assets"][0], "direction": "moon"}]}
        with pytest.raises(ValidationError):
            validate_analysis(bad, headline_only=False)

    def test_missing_required_asset_impact_is_rejected(self) -> None:
        # The article maps BTC, but the model returned no impact for it —
        # the whole point of the analysis is the pair direction/effect.
        no_impacts = {**VALID_RESULT, "primary_assets": []}
        with pytest.raises(MissingImpactError, match="BTC"):
            validate_analysis(no_impacts, headline_only=False, required_assets=["BTC"])

    def test_required_asset_covered_passes(self) -> None:
        analysis = validate_analysis(VALID_RESULT, headline_only=False, required_assets=["BTC"])
        assert analysis.primary_assets[0].direction.value == "bearish"

    def test_uncertain_direction_counts_as_an_assessment(self) -> None:
        uncertain = {
            **VALID_RESULT,
            "primary_assets": [{**VALID_RESULT["primary_assets"][0], "direction": "uncertain", "confidence": 0.1}],
        }
        analysis = validate_analysis(uncertain, headline_only=False, required_assets=["BTC"])
        assert analysis.primary_assets[0].direction.value == "uncertain"

    def test_no_required_assets_allows_empty_impacts(self) -> None:
        no_impacts = {**VALID_RESULT, "primary_assets": []}
        analysis = validate_analysis(no_impacts, headline_only=False, required_assets=[])
        assert analysis.primary_assets == []

    def test_pair_form_symbols_are_normalized_and_satisfy_coverage(self) -> None:
        # Local models often answer with the pair ("BTC-USDT") instead of the
        # base asset — that must count as covering BTC and be stored as BTC.
        pair_form = {
            **VALID_RESULT,
            "primary_assets": [{**VALID_RESULT["primary_assets"][0], "symbol": "btc-usdt"}],
        }
        analysis = validate_analysis(pair_form, headline_only=False, required_assets=["BTC"])
        assert analysis.primary_assets[0].symbol == "BTC"


@pytest.mark.unit
class TestPromptAndSchema:
    def test_schema_has_no_trade_instruction_fields(self) -> None:
        schema = str(analysis_json_schema()).lower()
        for banned in ("entry", "stop_loss", "take_profit", "position_size", "leverage"):
            assert banned not in schema

    def test_schema_forces_min_impacts_when_assets_are_mapped(self) -> None:
        # Prompts alone don't stop small models returning [] — the schema must.
        schema = analysis_json_schema(min_impacts=2)
        assert "primary_assets" in schema["required"]
        assert schema["properties"]["primary_assets"]["minItems"] == 2

        relaxed = analysis_json_schema()
        assert "minItems" not in relaxed["properties"]["primary_assets"]

    def test_prompt_carries_article_and_universe(self) -> None:
        article = {
            "title": "Bitcoin ETF sees record inflows",
            "publisher": "CoinDesk",
            "published_at": "2026-07-06T10:00:00Z",
            "published_at_precision": "minute",
            "canonical_url": "https://pub.example/etf",
            "assets": [{"asset": "BTC", "relevance": "direct"}],
            "body": "Inflows reached a record high.",
        }
        prompt = build_user_prompt(article, universe=UNIVERSE)
        assert "Bitcoin ETF sees record inflows" in prompt
        assert "BTC-USDT" in prompt
        assert "BTC (direct)" in prompt

    def test_prompt_marks_missing_body(self) -> None:
        prompt = build_user_prompt({"title": "t", "body": ""}, universe=UNIVERSE)
        assert "body unavailable" in prompt

    def test_prompt_lists_required_impact_assets(self) -> None:
        article = {
            "title": "t",
            "body": "b",
            "assets": [
                {"asset": "BTC", "relevance": "direct"},
                {"asset": "ETH", "relevance": "indirect"},
                {"asset": "UNI", "relevance": "direct"},  # not in universe → not required
                {"asset": "SOL", "relevance": "broad_market"},  # broad → not required
            ],
        }
        assert required_impact_assets(article, universe=UNIVERSE) == ["BTC", "ETH"]
        prompt = build_user_prompt(article, universe=UNIVERSE)
        assert "REQUIRED IMPACT ASSESSMENTS (each must appear in primary_assets): BTC, ETH" in prompt


class FakeAnalysisStore:
    """Queue/claim/complete surface of PostgresNewsStore."""

    def __init__(self, article: dict[str, Any]) -> None:
        self.article = article
        self.queue: list[dict[str, Any]] = []
        self.completed: list[dict[str, Any]] = []
        self.failed: list[dict[str, Any]] = []

    async def claim_next_analysis(self) -> dict[str, Any] | None:
        return self.queue.pop(0) if self.queue else None

    async def get_article(self, article_id: str) -> dict[str, Any] | None:
        return self.article if article_id == str(self.article["article_id"]) else None

    async def complete_analysis(
        self,
        analysis_id: str,
        *,
        result: dict[str, Any],
        model_id: str,
        prompt_version: str,
        backend: str | None = None,
    ) -> None:
        self.completed.append(
            {
                "analysis_id": analysis_id,
                "result": result,
                "model_id": model_id,
                "backend": backend,
                "prompt_version": prompt_version,
            }
        )

    async def fail_or_requeue_analysis(self, analysis_id: str, *, error: str, max_attempts: int) -> str:
        self.failed.append({"analysis_id": analysis_id, "error": error})
        return "failed"

    async def requeue_stale_running(self, *, stale_after_s: int, max_attempts: int) -> int:
        self.stale_sweeps = getattr(self, "stale_sweeps", 0) + 1
        return 0

    async def get_analysis(self, analysis_id: str):
        return {"analysis_id": analysis_id, "status": getattr(self, "analysis_status", "running")}


def make_worker(
    store: FakeAnalysisStore, llm: object, *, resolved_backend: str = "ollama", cancel_poll_s: float = 2.0
) -> NewsAnalysisWorker:
    requested_backends: list[str | None] = []
    requested_models: list[str | None] = []

    async def _resolve(requested: str | None, requested_model: str | None = None):
        requested_backends.append(requested)
        requested_models.append(requested_model)
        return llm, requested_model or "mock-model", requested or resolved_backend

    worker = NewsAnalysisWorker(
        store=store,  # type: ignore[arg-type] — duck-typed fake
        resolve_backend=_resolve,
        prompt_version="news-v1",
        universe=UNIVERSE,
        max_attempts=2,
        cancel_poll_s=cancel_poll_s,
    )
    worker.requested_backends = requested_backends  # type: ignore[attr-defined] — test probe
    worker.requested_models = requested_models  # type: ignore[attr-defined] — test probe
    return worker


def _article() -> dict[str, Any]:
    return {
        "article_id": uuid.uuid4(),
        "title": "Bitcoin ETF sees record inflows",
        "publisher": "CoinDesk",
        "published_at": "2026-07-06T10:00:00Z",
        "published_at_precision": "minute",
        "canonical_url": "https://pub.example/etf",
        "assets": [{"asset": "BTC", "relevance": "direct"}],
        "body": "Inflows reached a record high.",
    }


@pytest.mark.unit
class TestNewsAnalysisWorker:
    async def test_completes_valid_analysis_with_forced_disclaimer(self) -> None:
        article = _article()
        store = FakeAnalysisStore(article)
        store.queue.append({"analysis_id": str(uuid.uuid4()), "article_id": str(article["article_id"]), "attempts": 1})
        worker = make_worker(store, MockLLMClient(responses=[dict(VALID_RESULT)]))
        assert await worker.run_once() is True
        (done,) = store.completed
        assert done["result"]["disclaimer"] == RESEARCH_DISCLAIMER
        assert not store.failed

    async def test_invalid_llm_output_fails_the_analysis(self) -> None:
        article = _article()
        store = FakeAnalysisStore(article)
        store.queue.append({"analysis_id": str(uuid.uuid4()), "article_id": str(article["article_id"]), "attempts": 2})
        worker = make_worker(store, MockLLMClient(responses=[{"summary": ""}]))  # violates min_length
        assert await worker.run_once() is True
        assert store.failed and not store.completed

    async def test_empty_queue_is_a_noop(self) -> None:
        store = FakeAnalysisStore(_article())
        worker = make_worker(store, MockLLMClient(responses=[]))
        assert await worker.run_once() is False

    async def test_every_tick_sweeps_stale_running_rows(self) -> None:
        # A restart mid-call orphans 'running' rows forever (claims only take
        # 'queued') — the sweep is the only thing that frees them.
        store = FakeAnalysisStore(_article())
        worker = make_worker(store, MockLLMClient(responses=[]))
        await worker.run_once()
        await worker.run_once()
        assert getattr(store, "stale_sweeps", 0) == 2

    async def test_operator_cancel_aborts_the_in_flight_llm_call(self) -> None:
        # The worker is serial: a hung backend call (a CLI call ran for minutes)
        # must not hold the queue after the operator cancelled the row.
        class HangingLLM:
            def __init__(self) -> None:
                self.cancelled = False

            async def structured_call(self, **kwargs: object) -> None:
                try:
                    await asyncio.Event().wait()  # hangs forever
                except asyncio.CancelledError:
                    self.cancelled = True
                    raise

        article = _article()
        store = FakeAnalysisStore(article)
        store.analysis_status = "cancelled"  # operator cancelled while running
        store.queue.append({"analysis_id": str(uuid.uuid4()), "article_id": str(article["article_id"]), "attempts": 1})
        llm = HangingLLM()
        worker = make_worker(store, llm, cancel_poll_s=0.01)

        assert await asyncio.wait_for(worker.run_once(), timeout=2.0) is True

        assert llm.cancelled is True  # subprocess-killing cancellation propagated
        assert not store.completed
        (failure,) = store.failed
        assert "cancelled" in failure["error"]

    async def test_turkish_queue_row_localizes_the_call_and_provenance(self) -> None:
        # i18n P2: the queue's prompt_version carries the requested language —
        # a row queued as news-v1-tr must get the Turkish directive and
        # complete with the -tr prompt_version (calibration segmentation).
        article = _article()
        store = FakeAnalysisStore(article)
        store.queue.append(
            {
                "analysis_id": str(uuid.uuid4()),
                "article_id": str(article["article_id"]),
                "attempts": 1,
                "prompt_version": "news-v1-tr",
            }
        )
        llm = MockLLMClient(responses=[dict(VALID_RESULT)])
        worker = make_worker(store, llm)

        assert await worker.run_once() is True

        assert "TURKISH" in llm.calls[0]["system"]
        (done,) = store.completed
        assert done["prompt_version"] == "news-v1-tr"

    async def test_legacy_queue_row_without_prompt_version_stays_english(self) -> None:
        article = _article()
        store = FakeAnalysisStore(article)
        store.queue.append({"analysis_id": str(uuid.uuid4()), "article_id": str(article["article_id"]), "attempts": 1})
        llm = MockLLMClient(responses=[dict(VALID_RESULT)])
        worker = make_worker(store, llm)

        assert await worker.run_once() is True

        assert "TURKISH" not in llm.calls[0]["system"]
        (done,) = store.completed
        assert done["prompt_version"] == "news-v1"

    async def test_requested_backend_reaches_resolver_and_provenance(self) -> None:
        article = _article()
        store = FakeAnalysisStore(article)
        store.queue.append(
            {
                "analysis_id": str(uuid.uuid4()),
                "article_id": str(article["article_id"]),
                "attempts": 1,
                "backend": "cli",
            }
        )
        worker = make_worker(store, MockLLMClient(responses=[dict(VALID_RESULT)]))

        assert await worker.run_once() is True

        assert worker.requested_backends == ["cli"]  # type: ignore[attr-defined]
        (done,) = store.completed
        assert done["backend"] == "cli"

    async def test_the_model_queued_from_the_window_is_the_one_called(self) -> None:
        article = _article()
        store = FakeAnalysisStore(article)
        store.queue.append(
            {
                "analysis_id": str(uuid.uuid4()),
                "article_id": str(article["article_id"]),
                "attempts": 1,
                "backend": "cli",
                "requested_model": "opus",
            }
        )
        llm = MockLLMClient(responses=[dict(VALID_RESULT)])
        worker = make_worker(store, llm)

        assert await worker.run_once() is True

        assert worker.requested_models == ["opus"]  # type: ignore[attr-defined]
        assert llm.calls[0]["model"] == "opus"

    async def test_missing_pair_impact_is_a_recorded_failure(self) -> None:
        # Article maps BTC (direct) but the model omits primary_assets — the
        # analysis must NOT complete without the pair direction/effect.
        article = _article()
        store = FakeAnalysisStore(article)
        store.queue.append({"analysis_id": str(uuid.uuid4()), "article_id": str(article["article_id"]), "attempts": 2})
        worker = make_worker(store, MockLLMClient(responses=[{**VALID_RESULT, "primary_assets": []}]))

        assert await worker.run_once() is True

        assert not store.completed
        (failure,) = store.failed
        assert "BTC" in failure["error"]
        assert "impact" in failure["error"]
