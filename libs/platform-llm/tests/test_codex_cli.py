"""Codex CLI chat model: argv, schema, event parsing (no real CLI)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, SystemMessage
from platform_llm.codex_cli import ChatCodexCli, CodexCliError, parse_events, strict_schema
from platform_llm.langchain_client import LangChainClient
from platform_llm.metrics import llm_metrics
from platform_llm.providers import CODEX_CLI

pytestmark = pytest.mark.unit

SCHEMA = {
    "type": "object",
    "properties": {"label": {"type": "string"}, "note": {"type": "string", "default": ""}},
    "required": ["label"],
}


def _events(answer: str | None, **usage: int) -> str:
    """A ``--json`` event stream like the CLI prints, warnings included."""
    lines: list[dict[str, Any]] = [
        {"type": "thread.started", "thread_id": "t1"},
        {"type": "item.completed", "item": {"id": "i0", "type": "error", "message": "Ignoring malformed agent role"}},
        {"type": "turn.started"},
    ]
    if answer is not None:
        lines.append({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": answer}})
    lines.append(
        {
            "type": "turn.completed",
            "usage": {"input_tokens": 1000, "cached_input_tokens": 600, "output_tokens": 40, **usage},
        }
    )
    return "\n".join(json.dumps(line) for line in lines)


class FakeCli:
    """Records each call (and the schema file it was given) and replies from a queue."""

    def __init__(self, *replies: tuple[int, str, str]) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[list[str], str]] = []
        self.schemas: list[dict[str, Any] | None] = []

    async def __call__(self, argv: list[str], stdin: str) -> tuple[int, str, str]:
        self.calls.append((argv, stdin))
        path = argv[argv.index("--output-schema") + 1] if "--output-schema" in argv else None
        self.schemas.append(json.loads(Path(path).read_text()) if path else None)
        return self.replies.pop(0)


async def test_cli_runs_isolated_with_the_prompt_on_stdin() -> None:
    cli = FakeCli((0, _events('{"label": "x"}'), ""))
    chat = ChatCodexCli(model="gpt-x", cli_path="/opt/codex", runner=cli)

    reply = await chat.ainvoke([SystemMessage("be terse"), HumanMessage("classify this")])

    argv, stdin = cli.calls[0]
    assert argv[:3] == ["/opt/codex", "exec", "--json"]
    for flag in ("--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"):
        assert flag in argv
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert argv[argv.index("--model") + 1] == "gpt-x"
    disabled = {argv[i + 1] for i, arg in enumerate(argv) if arg == "--disable"}
    assert {"apps", "plugins", "hooks", "shell_tool", "multi_agent"} <= disabled
    assert 'web_search="disabled"' in argv
    assert argv[-2:] == ["--", "-"]
    assert stdin == "be terse\n\nclassify this"
    assert reply.content == '{"label": "x"}'


async def test_default_model_leaves_the_choice_to_the_cli() -> None:
    cli = FakeCli((0, _events("{}"), ""))
    await ChatCodexCli(runner=cli).ainvoke([HumanMessage("hi")])

    assert "--model" not in cli.calls[0][0]
    assert cli.schemas == [None]


def test_strict_schema_requires_every_field_and_drops_what_strict_mode_rejects() -> None:
    schema = {
        "type": "object",
        "properties": {
            "default": {"type": "string", "default": "x"},
            "kind": {"$ref": "#/$defs/Kind", "description": "dropped"},
            "items": {"type": "array", "items": {"type": "object", "properties": {"n": {"type": "integer"}}}},
        },
        "$defs": {"Kind": {"type": "string", "enum": ["a", "b"]}},
    }

    strict = strict_schema(schema)

    assert strict["required"] == ["default", "kind", "items"]
    assert strict["additionalProperties"] is False
    assert strict["properties"]["default"] == {"type": "string"}  # a property named "default" survives
    assert strict["properties"]["kind"] == {"$ref": "#/$defs/Kind"}
    nested = strict["properties"]["items"]["items"]
    assert nested["required"] == ["n"] and nested["additionalProperties"] is False
    assert "required" not in schema  # the caller's schema is left alone


def test_usage_reads_cached_input_from_the_turn_event() -> None:
    message = parse_events(0, _events("ok", cache_write_input_tokens=5), "")

    assert message.usage_metadata is not None
    assert message.usage_metadata["input_tokens"] == 1000
    assert message.usage_metadata["output_tokens"] == 40
    assert message.usage_metadata["input_token_details"] == {"cache_read": 600, "cache_creation": 5}


def test_a_transient_error_event_does_not_fail_a_finished_turn() -> None:
    stream = json.dumps({"type": "error", "message": "Reconnecting... 1/5"}) + "\n" + _events('{"label": "x"}')

    assert parse_events(0, stream, "").content == '{"label": "x"}'


def test_missing_login_is_reported_as_such() -> None:
    with pytest.raises(CodexCliError, match="codex login"):
        parse_events(1, "", "Error: Not logged in. Run `codex login`.")


@pytest.mark.parametrize(
    ("rc", "out", "err", "reason"),
    [
        (1, "", "banner\nERROR: invalid_json_schema", "invalid_json_schema"),
        (0, _events(None), "", "no answer"),
        (1, json.dumps({"type": "turn.failed", "error": {"message": "usage limit reached"}}), "", "usage limit"),
        (2, "not json at all", "unknown option", "unknown option"),
    ],
)
def test_cli_failures_raise_with_the_reason(rc: int, out: str, err: str, reason: str) -> None:
    with pytest.raises(CodexCliError, match=reason):
        parse_events(rc, out, err)


async def test_a_hung_cli_times_out() -> None:
    async def hang(argv: list[str], stdin: str) -> tuple[int, str, str]:
        await asyncio.sleep(10)
        return 0, "", ""

    chat = ChatCodexCli(timeout_s=0.01, runner=hang)
    with pytest.raises(TimeoutError):
        await chat.ainvoke([HumanMessage("hi")])


async def test_structured_call_hands_the_schema_to_the_cli_and_retries_invalid_json() -> None:
    cli = FakeCli((0, _events('{"note": "no label"}'), ""), (0, _events('{"label": "risk", "note": ""}'), ""))
    client = LangChainClient(
        profile=CODEX_CLI,
        factory=lambda model, _: ChatCodexCli(model=model, runner=cli),
        metrics=llm_metrics("platform_llm_test_codex_cli"),
    )

    result = await client.structured_call(
        system="sys", user="event", tool_name="label", input_schema=SCHEMA, model="default", max_tokens=256
    )

    assert result.data == {"label": "risk", "note": ""}
    assert result.cost_usd == 0  # subscription usage has no price
    assert result.input_tokens == 2000 and result.output_tokens == 80
    first = cli.schemas[0]
    assert first is not None
    assert first["title"] == "label" and first["required"] == ["label", "note"]
    assert "default" not in first["properties"]["note"]
    assert "did not match the required JSON schema" in cli.calls[1][1]
