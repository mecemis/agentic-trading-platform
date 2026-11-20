"""Unit tests for the codex/cloudflare clients and the backend registry."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.llm.cloudflare_client import CloudflareWorkersAiClient
from llm_research_svc.llm.codex_cli_client import CodexCliClient
from llm_research_svc.llm.registry import BackendNotAvailableError, build_registry

pytestmark = pytest.mark.unit

_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}}


class RecordingRunner:
    """Captures argv; returns a scripted (rc, stdout, stderr)."""

    def __init__(self, rc: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.rc, self.stdout, self.stderr = rc, stdout, stderr
        self.argv: list[str] | None = None

    async def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        self.argv = argv
        return (self.rc, self.stdout, self.stderr)


class TestCodexCliClient:
    async def test_exec_argv_and_json_extraction(self) -> None:
        runner = RecordingRunner(stdout='banner text\n{"answer": "ok"}\n')
        client = CodexCliClient(cli_path="codex", runner=runner)

        result = await client.structured_call(
            system="sys", user="usr", tool_name="t", input_schema=_SCHEMA, model="gpt-5.1", max_tokens=100
        )

        assert result.data == {"answer": "ok"}
        assert runner.argv is not None
        assert runner.argv[:3] == ["codex", "exec", "--skip-git-repo-check"]
        assert "model_reasoning_effort=low" in runner.argv
        assert "--model" in runner.argv and "gpt-5.1" in runner.argv
        assert "sys" in runner.argv[-1] and "usr" in runner.argv[-1]
        # ``--`` MUST immediately precede the positional prompt on Codex CLI
        # >=0.145: without it the CLI stops treating the prompt as positional
        # once any option comes first, falls back to reading stdin, and (since
        # the runner closes stdin) exits 1 on EOF. That took down every
        # codex-backed call in the platform with an error that pointed at the
        # schema instead of the argv.
        assert runner.argv[-2] == "--"
        # Native structured output: schema is passed as a temp file (≥0.144).
        assert "--output-schema" in runner.argv
        schema_arg = runner.argv[runner.argv.index("--output-schema") + 1]
        assert schema_arg.endswith(".json")

    async def test_default_model_omits_model_flag(self) -> None:
        runner = RecordingRunner(stdout='{"answer": "ok"}')
        client = CodexCliClient(runner=runner)

        await client.structured_call(
            system="s", user="u", tool_name="t", input_schema=_SCHEMA, model="default", max_tokens=10
        )

        assert runner.argv is not None
        assert "--model" not in runner.argv

    def test_strict_schema_requires_every_property_and_drops_defaults(self) -> None:
        from llm_research_svc.llm.codex_cli_client import _strict_schema

        schema = {
            "type": "object",
            "properties": {
                "a": {"type": "string", "default": ""},
                "b": {"type": "array", "items": {"type": "object", "properties": {"x": {"type": "number"}}}},
            },
            "required": ["b"],
        }

        strict = _strict_schema(schema)

        assert strict["required"] == ["a", "b"]
        assert strict["additionalProperties"] is False
        assert "default" not in strict["properties"]["a"]
        inner = strict["properties"]["b"]["items"]
        assert inner["required"] == ["x"] and inner["additionalProperties"] is False
        # The input schema is not mutated.
        assert schema["required"] == ["b"]

    async def test_nonzero_exit_raises(self) -> None:
        client = CodexCliClient(runner=RecordingRunner(rc=1, stderr="not logged in"))

        with pytest.raises(RuntimeError, match="not logged in"):
            await client.structured_call(
                system="s", user="u", tool_name="t", input_schema=_SCHEMA, model="default", max_tokens=10
            )


class _CfTransport(httpx.MockTransport):
    def __init__(self, response: dict[str, Any], status: int = 200) -> None:
        self.last_request: httpx.Request | None = None

        def handler(request: httpx.Request) -> httpx.Response:
            self.last_request = request
            return httpx.Response(status, json=response)

        super().__init__(handler)


class TestCloudflareWorkersAiClient:
    async def test_success_parses_string_response(self) -> None:
        transport = _CfTransport({"success": True, "result": {"response": '{"answer": "ok"}'}})
        http = httpx.AsyncClient(transport=transport)
        client = CloudflareWorkersAiClient(account_id="acc", api_token="tok", client=http)

        result = await client.structured_call(
            system="s", user="u", tool_name="t", input_schema=_SCHEMA, model="@cf/meta/llama-3.3", max_tokens=64
        )

        assert result.data == {"answer": "ok"}
        assert transport.last_request is not None
        assert "/accounts/acc/ai/run/@cf/meta/llama-3.3" in str(transport.last_request.url)
        assert transport.last_request.headers["authorization"] == "Bearer tok"
        payload = json.loads(transport.last_request.content)
        assert payload["messages"][0]["role"] == "system"
        assert payload["max_tokens"] == 64

    async def test_success_accepts_object_response(self) -> None:
        transport = _CfTransport({"success": True, "result": {"response": {"answer": "direct"}}})
        client = CloudflareWorkersAiClient(
            account_id="acc", api_token="tok", client=httpx.AsyncClient(transport=transport)
        )

        result = await client.structured_call(
            system="s", user="u", tool_name="t", input_schema=_SCHEMA, model="m", max_tokens=10
        )

        assert result.data == {"answer": "direct"}

    async def test_success_parses_openai_style_choices(self) -> None:
        # Current Workers AI chat models (llama-3.3, gpt-oss) are
        # OpenAI-compatible: result.choices[0].message.content, result.usage.
        transport = _CfTransport(
            {
                "success": True,
                "result": {
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"answer": "oai"}'}}],
                    "usage": {"prompt_tokens": 36, "completion_tokens": 10, "total_tokens": 46},
                },
            }
        )
        client = CloudflareWorkersAiClient(
            account_id="acc", api_token="tok", client=httpx.AsyncClient(transport=transport)
        )

        result = await client.structured_call(
            system="s", user="u", tool_name="t", input_schema=_SCHEMA, model="m", max_tokens=10
        )

        assert result.data == {"answer": "oai"}
        assert result.input_tokens == 36
        assert result.output_tokens == 10

    async def test_api_error_raises(self) -> None:
        transport = _CfTransport({"success": False, "errors": [{"code": 7000, "message": "no such model"}]})
        client = CloudflareWorkersAiClient(
            account_id="acc", api_token="tok", client=httpx.AsyncClient(transport=transport)
        )

        with pytest.raises(RuntimeError, match="cloudflare"):
            await client.structured_call(
                system="s", user="u", tool_name="t", input_schema=_SCHEMA, model="m", max_tokens=10
            )


class TestRegistry:
    def _settings(self, **over: Any) -> LLMResearchSettings:
        kwargs: dict[str, Any] = {"anthropic_api_key": "", "cloudflare_account_id": "", "cloudflare_api_token": ""}
        kwargs.update(over)
        return LLMResearchSettings(**kwargs)

    def test_ollama_always_available(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("llm_research_svc.llm.registry.shutil.which", lambda _: None)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        registry = build_registry(self._settings())

        assert registry.available() == ["ollama"]
        assert registry.default_backend == "ollama"

    def test_cli_backends_gated_on_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("llm_research_svc.llm.registry.shutil.which", lambda name: f"/bin/{name}")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        registry = build_registry(self._settings())

        assert set(registry.available()) == {"ollama", "cli", "codex"}

    def test_cloudflare_gated_on_both_credentials(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("llm_research_svc.llm.registry.shutil.which", lambda _: None)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        partial = build_registry(self._settings(cloudflare_account_id="acc"))
        assert "cloudflare" not in partial.available()

        full = build_registry(self._settings(cloudflare_account_id="acc", cloudflare_api_token="tok"))
        assert "cloudflare" in full.available()
        assert full.spec("cloudflare").default_model.startswith("@cf/")

    def test_resolve_falls_back_to_backend_default_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("llm_research_svc.llm.registry.shutil.which", lambda name: f"/bin/{name}")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        registry = build_registry(self._settings())

        # A model from another backend's list is replaced by the target default.
        _, model, backend = registry.resolve("codex", "qwen2.5:7b")
        assert (backend, model) == ("codex", "default")

        _, model, backend = registry.resolve(None, None)
        assert backend == "ollama"
        assert model in registry.spec("ollama").allowed_models or model == registry.spec("ollama").default_model

    def test_unknown_backend_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("llm_research_svc.llm.registry.shutil.which", lambda _: None)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        registry = build_registry(self._settings())

        with pytest.raises(BackendNotAvailableError):
            registry.resolve("anthropic", None)

    def test_env_default_backend_survives_when_available(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("llm_research_svc.llm.registry.shutil.which", lambda name: f"/bin/{name}")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        registry = build_registry(self._settings(llm_backend="cli"))

        assert registry.default_backend == "cli"

    def test_unavailable_env_default_falls_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("llm_research_svc.llm.registry.shutil.which", lambda _: None)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        registry = build_registry(self._settings(llm_backend="anthropic"))

        assert registry.default_backend == "ollama"


class TestCodexStrictSchema:
    """OpenAI strict mode rejects sibling keywords next to `$ref`.

    Pydantic emits `{"$ref": ..., "description": ...}` for any enum-typed field
    that carries a description, and the API answers with a 400 that codex
    surfaces only at the END of a chatty stderr — which is how it read as a
    stdin problem for an afternoon.
    """

    def test_ref_siblings_are_stripped(self) -> None:
        from llm_research_svc.llm.codex_cli_client import _strict_schema

        schema = {
            "type": "object",
            "properties": {
                "mood": {"$ref": "#/$defs/Mood", "description": "how it feels"},
                "name": {"type": "string"},
            },
            "$defs": {"Mood": {"enum": ["up", "down"], "type": "string"}},
        }
        out = _strict_schema(schema)
        assert out["properties"]["mood"] == {"$ref": "#/$defs/Mood"}
        # A ref without siblings is left alone, and normal fields are untouched.
        assert out["properties"]["name"]["type"] == "string"

    def test_defaults_are_dropped_and_all_keys_required(self) -> None:
        from llm_research_svc.llm.codex_cli_client import _strict_schema

        out = _strict_schema({"type": "object", "properties": {"a": {"type": "string", "default": "x"}}})
        assert "default" not in out["properties"]["a"]
        assert out["required"] == ["a"]
        assert out["additionalProperties"] is False


class TestCodexErrorSurfacing:
    """Codex prints its banner and 'Reading additional input from stdin...' even
    on SUCCESSFUL runs, so truncating stderr from the front surfaces only
    boilerplate and hides the actual API error."""

    def test_prefers_the_error_lines_over_the_banner(self) -> None:
        from llm_research_svc.llm.codex_cli_client import _meaningful_error

        stderr = (
            "Reading additional input from stdin...\n"
            "OpenAI Codex v0.145.0\n"
            "workdir: /repo\nmodel: gpt-5\nsandbox: danger-full-access\n"
            'ERROR: {"code": "invalid_json_schema", "message": "$ref cannot have keywords"}\n'
        )
        surfaced = _meaningful_error(stderr)
        assert "invalid_json_schema" in surfaced
        assert "OpenAI Codex v0.145.0" not in surfaced

    def test_falls_back_to_the_tail_not_the_head(self) -> None:
        from llm_research_svc.llm.codex_cli_client import _meaningful_error

        stderr = "\n".join(["banner line"] * 30 + ["the actual last thing that happened"])
        assert "the actual last thing that happened" in _meaningful_error(stderr)
