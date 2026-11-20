"""Unit tests for the composition root (no infra)."""

from __future__ import annotations

import pytest
from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.wiring import _models_for, build_runner


def test_build_runner_uses_local_ollama_by_default():
    """Default backend is local Ollama -> a runner is built without any key."""
    settings = LLMResearchSettings()  # llm_backend defaults to "ollama"
    runner = build_runner(settings, nats=object(), session_factory=object())  # type: ignore[arg-type]
    assert runner is not None


def test_ollama_uses_single_model_for_both_passes():
    settings = LLMResearchSettings(ollama_model="qwen2.5:14b")
    assert _models_for(settings) == ("qwen2.5:14b", "qwen2.5:14b")


def test_anthropic_keeps_classify_critique_split():
    settings = LLMResearchSettings(llm_backend="anthropic", classify_model="c", critique_model="k")
    assert _models_for(settings) == ("c", "k")


def test_build_runner_disabled_when_anthropic_backend_without_key(monkeypatch: pytest.MonkeyPatch):
    """anthropic backend + no key -> None so the service boots + idles safely."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    settings = LLMResearchSettings(llm_backend="anthropic", anthropic_api_key="")

    runner = build_runner(settings, nats=object(), session_factory=object())  # type: ignore[arg-type]

    assert runner is None
