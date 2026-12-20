"""Sources an operator adds from the dashboard: OpenAI-compatible APIs only."""

from __future__ import annotations

import pytest
from platform_llm.base import MockLLMClient
from platform_llm.custom_sources import (
    CustomSource,
    build_source_client,
    key_env_name,
    source_api_key,
)
from platform_llm.metrics import llm_metrics
from platform_llm.registry import BackendSpec, LLMBackendRegistry
from pydantic import ValidationError

pytestmark = pytest.mark.unit


def _source(**over: object) -> CustomSource:
    fields: dict[str, object] = {
        "name": "groq",
        "base_url": "https://api.groq.com/openai/v1",
        "models": ["llama-3.3-70b-versatile"],
    }
    fields.update(over)
    return CustomSource.model_validate(fields)


def test_a_valid_source_keeps_its_fields_and_defaults_to_json_schema() -> None:
    source = _source(models=[" m1 ", "m2"])

    assert source.name == "groq"
    assert source.models == ("m1", "m2")
    assert source.structured_output == "json_schema"


@pytest.mark.parametrize("name", ["ollama", "anthropic", "openai", "cli", "codex"])
def test_a_source_cannot_take_a_built_in_backend_name(name: str) -> None:
    with pytest.raises(ValidationError, match="built-in"):
        _source(name=name)


@pytest.mark.parametrize("name", ["", "G", "Groq", "1groq", "groq_x", "a" * 33, "gr oq", "../etc"])
def test_a_source_name_is_a_short_lowercase_slug(name: str) -> None:
    with pytest.raises(ValidationError):
        _source(name=name)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/v1",
        "file:///etc/passwd",
        "example.com/v1",
        "https://user:secret@example.com/v1",
        "https://example.com/v1?key=abc",
        "https://example.com/v1#frag",
        "https://",
    ],
)
def test_a_base_url_is_plain_http_or_https_without_credentials(url: str) -> None:
    with pytest.raises(ValidationError):
        _source(base_url=url)


def test_local_servers_over_http_are_allowed() -> None:
    assert _source(base_url="http://localhost:1234/v1").base_url == "http://localhost:1234/v1"


@pytest.mark.parametrize("models", [[], [""], ["m"] * 2, ["x" * 101], [f"m{i}" for i in range(21)]])
def test_models_are_one_to_twenty_distinct_short_names(models: list[str]) -> None:
    with pytest.raises(ValidationError):
        _source(models=models)


def test_structured_output_is_json_schema_or_prompt() -> None:
    assert _source(structured_output="prompt").structured_output == "prompt"
    with pytest.raises(ValidationError):
        _source(structured_output="tools")


def test_the_key_comes_from_an_env_var_named_after_the_source() -> None:
    # The name is derived, never typed in the dashboard: a free-form name would
    # let anyone who reaches the dashboard send SECURITY_JWT_SECRET to their URL.
    assert key_env_name("groq") == "LLM_KEY_GROQ"
    assert key_env_name("my-vllm") == "LLM_KEY_MY_VLLM"
    assert source_api_key("groq", environ={"LLM_KEY_GROQ": "k1"}) == "k1"
    assert source_api_key("groq", environ={}) == ""


def test_a_source_builds_a_client_named_after_itself() -> None:
    client = build_source_client(_source(), timeout_s=30.0, metrics=llm_metrics("test_custom"), environ={})

    assert client.profile.name == "groq"
    assert client.profile.method == "json_schema"


def test_a_prompt_mode_source_puts_the_schema_in_the_prompt() -> None:
    client = build_source_client(
        _source(structured_output="prompt"), timeout_s=30.0, metrics=llm_metrics("test_custom"), environ={}
    )

    assert client.profile.method == "prompt"
    assert client.profile.schema_in_prompt is True


def _registry() -> LLMBackendRegistry:
    builtin = BackendSpec(name="ollama", client=MockLLMClient(), default_model="m", allowed_models=("m",))
    return LLMBackendRegistry(specs={"ollama": builtin}, default_backend="ollama")


def test_custom_sources_join_and_leave_the_registry_beside_the_built_ins() -> None:
    registry = _registry()
    custom = BackendSpec(name="groq", client=MockLLMClient(), default_model="g1", allowed_models=("g1", "g2"))

    registry.replace_custom({"groq": custom})
    assert registry.available() == ["ollama", "groq"]
    assert registry.models_by_backend()["groq"] == ["g1", "g2"]

    registry.replace_custom({})
    assert registry.available() == ["ollama"]


def test_a_custom_spec_cannot_shadow_a_built_in_backend() -> None:
    registry = _registry()
    clash = BackendSpec(name="ollama", client=MockLLMClient(), default_model="x", allowed_models=("x",))

    with pytest.raises(ValueError, match="built-in"):
        registry.replace_custom({"ollama": clash})
