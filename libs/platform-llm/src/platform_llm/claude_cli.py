"""Claude Code CLI as a LangChain chat model (no API key).

Runs ``claude -p`` in headless mode, which uses the operator's existing CLI
login (a Claude subscription) instead of an ``ANTHROPIC_API_KEY``. The CLI is
started in an isolated mode: no tools, no hooks, no MCP servers, no project
instructions, no saved session, and an empty working directory. Only the
prompt reaches the model.

The prompt goes in on stdin, never through a shell. The reply is the CLI's
``--output-format json`` envelope; its ``result`` text becomes the message and
its ``usage`` the token counts. Structured output is requested by the caller
(the schema is spelled out in the prompt and the JSON object extracted from the
reply), so this class stays a plain text model.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langchain_core.messages.ai import UsageMetadata
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ConfigDict

#: (argv, stdin text) -> (return code, stdout, stderr)
CliRunner = Callable[[list[str], str], Awaitable[tuple[int, str, str]]]

#: Turns off hooks even where the operator's settings define some.
_NO_HOOKS = json.dumps({"disableAllHooks": True})

#: The CLI reports a missing login on stdout and exits 1 with stderr empty.
_AUTH_MARKERS = ("not logged in", "please run /login", "invalid api key")


class ClaudeCliError(RuntimeError):
    """The CLI exited with an error or returned an unreadable reply."""


async def run_cli(argv: list[str], stdin: str) -> tuple[int, str, str]:
    """Run the CLI without a shell in an empty working directory."""
    with tempfile.TemporaryDirectory(prefix="claude-cli-") as cwd:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        try:
            out, err = await proc.communicate(stdin.encode())
        except asyncio.CancelledError:
            # A timeout cancels us mid-call: reap the child so timed-out calls
            # do not pile up as orphaned processes.
            proc.kill()
            await proc.wait()
            raise
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


class ChatClaudeCli(BaseChatModel):
    """Chat model backed by the ``claude`` command-line tool."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    model: str
    cli_path: str = "claude"
    timeout_s: float = 120.0
    runner: CliRunner = run_cli

    @property
    def _llm_type(self) -> str:
        return "claude-cli"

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
        raise NotImplementedError("ChatClaudeCli is async-only; use ainvoke")

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        system, prompt = split_messages(messages)
        argv = self.argv(system)
        rc, out, err = await asyncio.wait_for(self.runner(argv, prompt), timeout=self.timeout_s)
        message = parse_reply(rc, out, err)
        return ChatResult(generations=[ChatGeneration(message=message)])

    def argv(self, system: str) -> list[str]:
        return [
            self.cli_path,
            "-p",
            "--output-format",
            "json",
            "--model",
            self.model,
            "--system-prompt",
            system,
            "--safe-mode",
            "--settings",
            _NO_HOOKS,
            "--tools",
            "",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--no-session-persistence",
        ]


def split_messages(messages: Sequence[BaseMessage]) -> tuple[str, str]:
    """(system prompt, conversation as one prompt) for a single-turn CLI call."""
    system = "\n\n".join(m.text for m in messages if isinstance(m, SystemMessage))
    turns = []
    for m in messages:
        if isinstance(m, SystemMessage):
            continue
        text = m.text
        turns.append(f"Your previous answer:\n{text}" if isinstance(m, AIMessage) else text)
    return system, "\n\n".join(turns)


def parse_reply(rc: int, out: str, err: str) -> AIMessage:
    """The CLI's JSON envelope as an :class:`AIMessage` with token usage."""
    if any(marker in (out + err).lower() for marker in _AUTH_MARKERS):
        raise ClaudeCliError(
            f"the Claude CLI is not logged in for this process (exit {rc}); run `claude` once and log in"
        )
    try:
        envelope = json.loads(out)
    except json.JSONDecodeError as exc:
        reason = (err.strip() or out.strip())[:300]
        raise ClaudeCliError(f"claude CLI exited {rc}: {reason}") from exc
    if not isinstance(envelope, dict):
        raise ClaudeCliError("claude CLI reply was not a JSON object")
    result = envelope.get("result")
    if rc != 0 or envelope.get("is_error") or not isinstance(result, str):
        raise ClaudeCliError(f"claude CLI exited {rc}: {str(result or envelope.get('subtype', ''))[:300]}")
    return AIMessage(content=result, usage_metadata=_usage(envelope.get("usage")))


def _usage(raw: Any) -> UsageMetadata:
    usage = raw if isinstance(raw, dict) else {}
    cache_read = int(usage.get("cache_read_input_tokens") or 0)
    cache_write = int(usage.get("cache_creation_input_tokens") or 0)
    input_tokens = int(usage.get("input_tokens") or 0) + cache_read + cache_write
    output_tokens = int(usage.get("output_tokens") or 0)
    return UsageMetadata(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        input_token_details={"cache_read": cache_read, "cache_creation": cache_write},
    )
