"""The library needs no app settings class: any object with the LLMSettings fields works."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from platform_llm.metrics import llm_metrics
from platform_llm.registry import build_registry
from platform_llm.settings import LLMSettings

pytestmark = pytest.mark.unit


@dataclass(frozen=True)
class _MinimalSettings:
    llm_backend: str = "ollama"
    llm_timeout_s: float = 30.0
    ollama_base_url: str = "http://localhost:11434"
    ollama_default_model: str = "tiny-model"
    allowed_model_list: tuple[str, ...] = ("tiny-model", "other-model")
    anthropic_api_key: str = ""
    anthropic_models: str = ""
    anthropic_default_model: str = ""
    anthropic_effort: str = ""
    openai_api_key: str = ""
    openai_base_url: str = ""
    openai_model_list: tuple[str, ...] = ()
    claude_cli_enabled: bool = False
    claude_cli_path: str = "claude"
    claude_cli_timeout_s: float = 60.0
    claude_cli_model_list: tuple[str, ...] = ()
    codex_cli_enabled: bool = False
    codex_cli_path: str = "codex"
    codex_cli_timeout_s: float = 60.0
    codex_cli_model_list: tuple[str, ...] = ()


def test_a_service_builds_the_registry_from_its_own_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange: no cloud keys in the environment either
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings: LLMSettings = _MinimalSettings()

    # Act
    registry = build_registry(settings, metrics=llm_metrics("platform_llm_test_registry"))

    # Assert: local Ollama is always offered, with this service's default model
    assert registry.available() == ["ollama"]
    _, model, backend = registry.resolve(None, None)
    assert (model, backend) == ("tiny-model", "ollama")
    assert registry.resolve(None, "other-model")[1] == "other-model"
