"""Claude CLI implementation of :class:`LLMClient` (no API key).

Shells out to the Claude Code CLI in headless mode (``claude -p``), which uses
the operator's existing CLI auth instead of an ``ANTHROPIC_API_KEY``. The model
is instructed to return ONLY a JSON object matching ``input_schema``; we extract
the JSON from stdout. The subprocess runner is injected so the client is
unit-testable without invoking the real CLI.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from llm_research_svc.llm.base import LLMResult
from platform_observability import get_logger

logger = get_logger(__name__)

# argv -> (returncode, stdout, stderr)
CliRunner = Callable[[list[str]], Awaitable[tuple[int, str, str]]]


async def _default_runner(argv: list[str]) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        # stdin MUST be closed: with an inherited service pipe that never
        # reaches EOF, codex exec blocks forever on "Reading additional
        # input from stdin..." — the prompt is argv-only for these CLIs.
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await proc.communicate()
    except asyncio.CancelledError:
        # A wait_for timeout cancels us mid-communicate — reap the child so
        # timed-out CLI calls don't accumulate as orphaned processes.
        proc.kill()
        raise
    return (proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace"))


#: The CLI reports a missing session on STDOUT and exits 1, leaving stderr
#: empty. Reporting stderr alone therefore produced "claude CLI exited 1: " with
#: no reason at all, which is how an ordinary auth problem looked like a bug in
#: the analysis for a while.
_AUTH_MARKERS = ("not logged in", "please run /login", "invalid api key")


def _failure_reason(rc: int, out: str, err: str) -> str:
    """The most useful line available, wherever the CLI happened to print it."""
    text = (err.strip() or out.strip())[:300]
    if any(marker in (out + err).lower() for marker in _AUTH_MARKERS):
        return (
            f"the Claude CLI is not authenticated in this process's context (exit {rc}). "
            "The CLI keeps two credential copies — the macOS keychain and "
            "~/.claude/.credentials.json — and prefers the keychain wherever it can read it. "
            "A stale keychain entry therefore shadows a perfectly good file, and only in the "
            "contexts that CAN reach the keychain, which is why the same CLI can work from a "
            "terminal and fail from a service. Compare the expiry of both copies before "
            "assuming the login is gone."
        )
    return f"claude CLI exited {rc}: {text}"


def _extract_json(text: str) -> dict[str, Any]:
    """Pull the first top-level JSON object out of CLI output (tolerant of
    prose / markdown fences)."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("no JSON object found in CLI output")
    parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("CLI output JSON was not an object")
    return parsed


class ClaudeCliClient:
    """Structured-output client backed by the Claude Code CLI."""

    def __init__(
        self,
        *,
        cli_path: str = "claude",
        timeout_s: int = 120,
        runner: CliRunner | None = None,
    ) -> None:
        self._cli_path = cli_path
        self._timeout_s = timeout_s
        self._runner = runner or _default_runner

    async def structured_call(
        self,
        *,
        system: str,
        user: str,
        tool_name: str,
        input_schema: dict[str, Any],
        model: str,
        max_tokens: int,
    ) -> LLMResult:
        prompt = (
            f"{system}\n\n{user}\n\n"
            f"Respond with ONLY a single JSON object for '{tool_name}' that conforms to this "
            f"JSON schema. No prose, no markdown fences:\n{json.dumps(input_schema)}"
        )
        argv = [self._cli_path, "-p", prompt, "--model", model]
        rc, out, err = await asyncio.wait_for(self._runner(argv), timeout=self._timeout_s)
        if rc != 0:
            raise RuntimeError(_failure_reason(rc, out, err))
        data = _extract_json(out)
        return LLMResult(data=data, model_id=model, raw=out)
