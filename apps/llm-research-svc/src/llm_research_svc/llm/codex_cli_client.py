"""Codex CLI implementation of :class:`LLMClient` (no API key).

Shells out to the OpenAI Codex CLI in non-interactive mode (``codex exec``),
which uses the operator's existing CLI auth. The model is instructed to
return ONLY a JSON object matching ``input_schema``; the JSON is extracted
tolerantly from stdout (same extraction as the Claude CLI client). The
subprocess runner is injected so the client is unit-testable without
invoking the real CLI.

Model ``"default"`` (or empty) omits ``--model`` so the CLI's configured
default model is used — Codex model names churn faster than this codebase.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import tempfile
from typing import Any

from llm_research_svc.llm.base import LLMResult
from llm_research_svc.llm.cli_client import CliRunner, _default_runner, _extract_json
from platform_observability import get_logger

logger = get_logger(__name__)

#: Sentinel model value meaning "let the CLI pick its configured default".
DEFAULT_MODEL = "default"


def _strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Transform a pydantic JSON schema into OpenAI strict-mode form.

    ``--output-schema`` goes through OpenAI structured outputs, whose strict
    validator requires EVERY property key listed in ``required`` (optional
    fields are expressed by the model emitting their default-ish value, e.g.
    ``""``/``[]``), rejects the ``default`` keyword pydantic emits, and rejects
    any sibling keyword next to a ``$ref``.

    That last one bites whenever an enum-typed field carries a description:
    pydantic emits ``{"$ref": "#/$defs/Foo", "description": "..."}`` and the API
    answers ``$ref cannot have keywords {'description'}`` with a 400. The
    description is dropped rather than the ref — the enum's own values carry the
    meaning, and the prompt explains the field anyway.
    """
    out = copy.deepcopy(schema)

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"].keys())
                node["additionalProperties"] = False
            node.pop("default", None)
            if "$ref" in node and len(node) > 1:
                ref = node["$ref"]
                node.clear()
                node["$ref"] = ref
                return
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(out)
    return out


def _meaningful_error(stderr: str) -> str:
    """Pull the actual failure out of codex's chatty stderr.

    Codex always prints a banner (version, workdir, model, sandbox, session id)
    and the line "Reading additional input from stdin..." — even on SUCCESSFUL
    runs. Truncating stderr from the FRONT therefore surfaces nothing but
    boilerplate, which is how an ``invalid_json_schema`` 400 spent an afternoon
    looking like a stdin problem. Prefer the lines that actually say ERROR, and
    fall back to the TAIL rather than the head.
    """
    lines = [line for line in stderr.splitlines() if line.strip()]
    flagged = [line for line in lines if "ERROR" in line or "error" in line.lower()]
    chosen = flagged or lines[-12:]
    return " | ".join(chosen)[-600:]


class CodexCliClient:
    """Structured-output client backed by the OpenAI Codex CLI."""

    def __init__(
        self,
        *,
        cli_path: str = "codex",
        timeout_s: int = 180,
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
        # --skip-git-repo-check: the service does not run from a repo;
        # exec mode is read-only text generation, no workspace access needed.
        # model_reasoning_effort=low overrides operator configs tuned for
        # coding sessions (xhigh took >10 min per call live) — structured
        # JSON classification needs speed, not deep deliberation.
        # --output-schema (Codex CLI ≥0.144) constrains the final message to
        # the schema natively; the prompt instruction alone left the model
        # free to emit malformed JSON.
        schema_fd, schema_path = tempfile.mkstemp(suffix=".json", prefix="codex-schema-")
        try:
            with os.fdopen(schema_fd, "w") as schema_file:
                json.dump(_strict_schema(input_schema), schema_file)
            argv = [
                self._cli_path,
                "exec",
                "--skip-git-repo-check",
                "-c",
                "model_reasoning_effort=low",
                "--output-schema",
                schema_path,
            ]
            if model and model != DEFAULT_MODEL:
                argv.extend(["--model", model])
            # ``--`` is REQUIRED before the positional prompt on Codex CLI
            # >=0.145. Without it the CLI stops recognising the prompt as a
            # positional argument once any option precedes it, prints "Reading
            # additional input from stdin..." and blocks on stdin. In this
            # service the subprocess has no stdin, so it gets an immediate EOF
            # and exits 1 — which is how every codex-backed call in the platform
            # started failing (news classification included), with an error
            # message that pointed at the schema rather than the argv.
            argv.append("--")
            argv.append(prompt)
            rc, out, err = await asyncio.wait_for(self._runner(argv), timeout=self._timeout_s)
        finally:
            try:
                os.unlink(schema_path)
            except OSError:  # pragma: no cover — best-effort temp cleanup
                pass
        if rc != 0:
            raise RuntimeError(f"codex CLI exited {rc}: {_meaningful_error(err)}")
        data = _extract_json(out)
        return LLMResult(data=data, model_id=model or DEFAULT_MODEL, raw=out)
