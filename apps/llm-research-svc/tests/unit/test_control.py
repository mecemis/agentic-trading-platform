"""Unit tests for runtime control (validation + status/view helpers).

Persistence (load/set against research.control) is verified live post-deploy to
avoid clobbering the singleton row the running service uses.
"""

from __future__ import annotations

import pytest
from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import (
    BackendNotAllowedError,
    ControlState,
    ModelNotAllowedError,
    ResearchControl,
)
from llm_research_svc.main import _control_view, status_snapshot


def _control(**over) -> ResearchControl:
    kwargs = dict(
        session_factory=None,  # type: ignore[arg-type] — validation-only tests never touch the DB
        default_enabled=True,
        default_model="qwen2.5:7b",
        allowed_models=["qwen2.5:7b", "qwen2.5:14b"],
    )
    kwargs.update(over)
    return ResearchControl(**kwargs)  # type: ignore[arg-type]


def test_validate_model_rejects_unknown():
    with pytest.raises(ModelNotAllowedError):
        _control()._validate_model("gpt-4o")


async def test_set_state_validates_model_before_touching_db():
    # session_factory is None -> a bad model must raise before any DB access.
    with pytest.raises(ModelNotAllowedError):
        await _control().set_state(model="not-allowed")


def test_allowed_models_property():
    assert _control(allowed_models=["a", "b"]).allowed_models == ["a", "b"]


async def test_get_state_returns_default_before_load():
    state = await _control(default_enabled=False, default_model="qwen2.5:14b").get_state()
    assert state.enabled is False
    assert state.model == "qwen2.5:14b"


def test_status_snapshot_reports_control_state():
    snap = status_snapshot(LLMResearchSettings(), ControlState(enabled=False, model="qwen2.5:14b", backend="ollama"))
    assert snap["enabled"] is False
    assert snap["model"] == "qwen2.5:14b"
    assert snap["backend"] == "ollama"


def test_status_snapshot_reports_switched_backend():
    snap = status_snapshot(LLMResearchSettings(), ControlState(enabled=True, model="default", backend="codex"))
    assert snap["backend"] == "codex"


def test_control_view_falls_back_to_settings_without_state():
    view = _control_view(LLMResearchSettings(), None)
    assert view["backend"] == "ollama"
    assert "qwen2.5:7b" in view["allowed_models"]
    assert view["allowed_backends"] == ["ollama"]
    assert "ollama" in view["backends"]


def _multi_backend_control(**over) -> ResearchControl:
    kwargs = dict(
        session_factory=None,  # type: ignore[arg-type] — validation-only tests never touch the DB
        default_enabled=True,
        default_model="qwen2.5:7b",
        allowed_models=["qwen2.5:7b", "qwen2.5:14b"],
        default_backend="ollama",
        models_by_backend={
            "ollama": ["qwen2.5:7b", "qwen2.5:14b"],
            "codex": ["default"],
            "cloudflare": ["@cf/meta/llama-3.3-70b-instruct-fp8-fast"],
        },
        default_models={
            "ollama": "qwen2.5:7b",
            "codex": "default",
            "cloudflare": "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
        },
    )
    kwargs.update(over)
    return ResearchControl(**kwargs)  # type: ignore[arg-type]


def test_backend_switch_validates_availability():
    with pytest.raises(BackendNotAllowedError):
        _multi_backend_control()._validate_backend("anthropic")


async def test_backend_switch_rejected_before_db():
    # session_factory is None -> an unavailable backend must raise before DB access.
    with pytest.raises(BackendNotAllowedError):
        await _multi_backend_control().set_state(backend="anthropic")


async def test_model_validated_against_target_backend():
    # qwen belongs to ollama; picking it while switching to codex must fail.
    with pytest.raises(ModelNotAllowedError):
        await _multi_backend_control().set_state(backend="codex", model="qwen2.5:7b")


def test_allowed_models_follows_active_backend():
    control = _multi_backend_control()
    assert control.allowed_models == ["qwen2.5:7b", "qwen2.5:14b"]
    assert sorted(control.allowed_backends) == ["cloudflare", "codex", "ollama"]
