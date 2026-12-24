"""A model picked in a squeeze window reaches the call."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from llm_research_svc.squeeze_analysis import api as squeeze_api
from llm_research_svc.squeeze_analysis.analyzer import SqueezeAnalyzer

pytestmark = pytest.mark.unit


class _Stop(Exception):
    """Raised by the resolver once it has seen what it was asked for."""


class _FakeBuilder:
    async def build(self, *, symbol: str, exchange: str, direction: str) -> str:
        return symbol

    async def build_batch(self, *, symbols: list[str], exchange: str, direction: str) -> list[Any]:
        return [type("Ctx", (), {"symbol": s})() for s in symbols]


class _RecordingAnalyzer:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def analyze(self, context: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"ok": True}

    async def analyze_batch(self, contexts: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"ok": True}


def _client(analyzer: _RecordingAnalyzer) -> TestClient:
    squeeze_api.init_squeeze_analysis_api(
        squeeze_api.SqueezeAnalysisContext(
            builder=_FakeBuilder(),  # type: ignore[arg-type]
            analyzer=analyzer,  # type: ignore[arg-type]
            default_backend="ollama",
            allowed_backends=("ollama", "codex"),
        )
    )
    app = FastAPI()
    app.include_router(squeeze_api.router)
    return TestClient(app)


def test_the_single_symbol_window_sends_its_model_on() -> None:
    analyzer = _RecordingAnalyzer()

    resp = _client(analyzer).post("/squeeze-analysis/BTC-USDT/analyze", json={"backend": "codex", "model": "c2"})

    assert resp.status_code == 200, resp.text
    assert (analyzer.calls[0]["backend"], analyzer.calls[0]["model"]) == ("codex", "c2")


def test_the_batch_window_sends_its_model_on() -> None:
    analyzer = _RecordingAnalyzer()

    resp = _client(analyzer).post(
        "/squeeze-analysis/batch", json={"symbols": ["BTC-USDT", "ETH-USDT"], "backend": "codex", "model": "c2"}
    )

    assert resp.status_code == 200, resp.text
    assert (analyzer.calls[0]["backend"], analyzer.calls[0]["model"]) == ("codex", "c2")


@pytest.mark.parametrize("method", ["analyze", "analyze_batch"])
async def test_the_analyzer_asks_its_job_for_the_picked_model(method: str) -> None:
    seen: list[tuple[str | None, str | None]] = []

    async def resolve(requested: str | None, requested_model: str | None = None) -> Any:
        seen.append((requested, requested_model))
        raise _Stop

    analyzer = SqueezeAnalyzer(resolve_backend=resolve)
    with pytest.raises(_Stop):
        if method == "analyze":
            await analyzer.analyze(object(), backend="codex", model="c2")  # type: ignore[arg-type]
        else:
            await analyzer.analyze_batch([], direction="short", backend="codex", model="c2")

    assert seen == [("codex", "c2")]
