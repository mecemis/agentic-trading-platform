"""OpenAI Codex CLI as a LangChain chat model (no API key).

Runs ``codex exec`` non-interactively on the operator's existing Codex login
(a ChatGPT subscription) instead of an ``OPENAI_API_KEY``. The CLI is started
isolated: the operator's ``config.toml`` and exec-policy rules are ignored,
apps, plugins, hooks, MCP connectors, sub-agents, shell and web search are
turned off, the sandbox is read-only, nothing is saved, and the working
directory is an empty temp folder. Only the prompt reaches the model.

The prompt goes in on stdin (``-`` as the positional prompt, after ``--``:
without the separator newer CLIs stop treating it as the prompt). The reply is
read from ``--json`` events: the last ``agent_message`` is the answer and
``turn.completed`` carries the token usage.

When the caller passes ``output_schema``, it is handed to ``--output-schema``
so the final message is constrained natively, after converting it to the
strict form OpenAI structured outputs require.
"""

from __future__ import annotations

import asyncio
import copy
import json
import tempfile
from pathlib import Path
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.messages.ai import UsageMetadata
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ConfigDict

from llm_research_svc.llm.claude_cli import CliRunner, run_cli, split_messages

#: Model value that leaves ``--model`` out, so the CLI picks its own default.
DEFAULT_MODEL = "default"

#: CLI features that could reach outside the prompt. Turned off per call so an
#: operator's interactive Codex setup never leaks into a classification.
_DISABLED_FEATURES = (
    "apps",
    "plugins",
    "hooks",
    "multi_agent",
    "shell_tool",
    "unified_exec",
    "browser_use",
    "computer_use",
    "image_generation",
)

#: Wording the CLI uses when there is no usable login.
_AUTH_MARKERS = ("not logged in", "codex login", "401 unauthorized", "refresh token")

#: Keys whose value is a map of name -> schema, not a schema itself.
_SCHEMA_MAPS = ("properties", "$defs", "definitions", "patternProperties")
#: Keys whose value is one schema or a list of schemas.
_SCHEMA_SLOTS = ("items", "additionalItems", "not", "anyOf", "oneOf", "allOf", "prefixItems")


class CodexCliError(RuntimeError):
    """The CLI exited with an error or returned no answer."""


class ChatCodexCli(BaseChatModel):
    """Chat model backed by the ``codex`` command-line tool."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    model: str = DEFAULT_MODEL
    cli_path: str = "codex"
    timeout_s: float = 600.0
    #: Operator configs are often tuned for long coding sessions; a JSON
    #: classification needs speed, not deep deliberation.
    reasoning_effort: str = "low"
    runner: CliRunner = run_cli

    @property
    def _llm_type(self) -> str:
        return "codex-cli"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        return {"model": self.model, "cli_path": self.cli_path}

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError("ChatCodexCli is async-only; use ainvoke")

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        output_schema: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        system, conversation = split_messages(messages)
        prompt = f"{system}\n\n{conversation}" if system else conversation
        with tempfile.TemporaryDirectory(prefix="codex-cli-") as workdir:
            schema_path = None
            if output_schema is not None:
                schema_path = Path(workdir) / "schema.json"
                schema_path.write_text(json.dumps(strict_schema(output_schema)))
            argv = self.argv(workdir, schema_path)
            rc, out, err = await asyncio.wait_for(self.runner(argv, prompt), timeout=self.timeout_s)
        message = parse_events(rc, out, err)
        return ChatResult(generations=[ChatGeneration(message=message)])

    def argv(self, workdir: str, schema_path: Path | None = None) -> list[str]:
        argv = [
            self.cli_path,
            "exec",
            "--json",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--cd",
            workdir,
            "-c",
            f"model_reasoning_effort={self.reasoning_effort}",
            "-c",
            'web_search="disabled"',
        ]
        for feature in _DISABLED_FEATURES:
            argv += ["--disable", feature]
        if schema_path is not None:
            argv += ["--output-schema", str(schema_path)]
        if self.model and self.model != DEFAULT_MODEL:
            argv += ["--model", self.model]
        return [*argv, "--", "-"]


def parse_events(rc: int, out: str, err: str) -> AIMessage:
    """The CLI's ``--json`` event stream as an :class:`AIMessage` with token usage."""
    answer: str | None = None
    usage: dict[str, Any] = {}
    failures: list[str] = []
    for line in out.splitlines():
        event = _json_object(line)
        kind = event.get("type")
        raw_item = event.get("item")
        item: dict[str, Any] = raw_item if isinstance(raw_item, dict) else {}
        if kind == "item.completed" and item.get("type") == "agent_message":
            answer = str(item.get("text", ""))
        elif kind == "turn.completed" and isinstance(event.get("usage"), dict):
            usage = event["usage"]
        elif kind == "turn.failed":
            error = event.get("error")
            failures.append(str(error.get("message", error) if isinstance(error, dict) else error))
        elif kind == "error":
            failures.append(str(event.get("message", "")))

    # Error events can be transient (a reconnect that then succeeds), so they
    # only explain a failure; they do not cause one.
    if rc == 0 and answer is not None:
        return AIMessage(content=answer, usage_metadata=_usage(usage))
    if any(marker in (out + err).lower() for marker in _AUTH_MARKERS):
        raise CodexCliError(f"the Codex CLI is not logged in for this process (exit {rc}); run `codex login`")
    reason = " | ".join(failures) or _stderr_reason(err) or "no answer in the event stream"
    raise CodexCliError(f"codex CLI exited {rc}: {reason[:600]}")


def strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """``schema`` in the strict form OpenAI structured outputs accept.

    Strict mode wants every property listed in ``required`` and
    ``additionalProperties: false`` on every object, rejects ``default``, and
    rejects any keyword next to a ``$ref``. The answer is still validated
    against the original schema afterwards, which these changes only narrow.
    """
    out = copy.deepcopy(schema)
    _make_strict(out)
    return out


def _make_strict(node: dict[str, Any]) -> None:
    if "$ref" in node:
        ref = node["$ref"]
        node.clear()
        node["$ref"] = ref
        return
    node.pop("default", None)
    properties = node.get("properties")
    if isinstance(properties, dict):
        node["required"] = list(properties)
        node["additionalProperties"] = False
    for key in _SCHEMA_MAPS:
        children = node.get(key)
        if isinstance(children, dict):
            for child in children.values():
                if isinstance(child, dict):
                    _make_strict(child)
    for key in _SCHEMA_SLOTS:
        slot = node.get(key)
        for child in slot if isinstance(slot, list) else [slot]:
            if isinstance(child, dict):
                _make_strict(child)


def _json_object(line: str) -> dict[str, Any]:
    try:
        value = json.loads(line)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _stderr_reason(err: str) -> str:
    """The lines that name the failure; Codex prints a banner even on success."""
    lines = [line for line in err.splitlines() if line.strip()]
    flagged = [line for line in lines if "error" in line.lower()]
    return " | ".join(flagged or lines[-5:])


def _usage(raw: dict[str, Any]) -> UsageMetadata:
    # input_tokens already includes the cached part (OpenAI convention).
    input_tokens = int(raw.get("input_tokens") or 0)
    output_tokens = int(raw.get("output_tokens") or 0)
    return UsageMetadata(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        input_token_details={
            "cache_read": int(raw.get("cached_input_tokens") or 0),
            "cache_creation": int(raw.get("cache_write_input_tokens") or 0),
        },
    )
