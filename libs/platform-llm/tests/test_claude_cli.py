"""Claude Code CLI chat model: argv, prompt, reply parsing (no real CLI)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from platform_llm.claude_cli import ChatClaudeCli, ClaudeCliError, parse_reply, split_messages
from platform_llm.langchain_client import LangChainClient
from platform_llm.metrics import llm_metrics
from platform_llm.providers import CLAUDE_CLI

pytestmark = pytest.mark.unit

SCHEMA = {
    "type": "object",
    "properties": {"label": {"type": "string"}},
    "required": ["label"],
    "additionalProperties": False,
}


def _envelope(result: str, **extra: Any) -> str:
    return json.dumps(
        {
            "type": "result",
            "is_error": False,
            "result": result,
            "usage": {
                "input_tokens": 10,
                "cache_read_input_tokens": 100,
                "cache_creation_input_tokens": 5,
                "output_tokens": 7,
            },
            **extra,
        }
    )


class FakeCli:
    """Records each call and replies from a queue."""

    def __init__(self, *replies: tuple[int, str, str]) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[list[str], str]] = []

    async def __call__(self, argv: list[str], stdin: str) -> tuple[int, str, str]:
        self.calls.append((argv, stdin))
        return self.replies.pop(0)


async def test_cli_runs_isolated_with_the_prompt_on_stdin() -> None:
    cli = FakeCli((0, _envelope('{"label": "x"}'), ""))
    chat = ChatClaudeCli(model="sonnet", cli_path="/opt/claude", runner=cli)

    reply = await chat.ainvoke([SystemMessage("be terse"), HumanMessage("classify this")])

    argv, stdin = cli.calls[0]
    assert argv[:2] == ["/opt/claude", "-p"]
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert argv[argv.index("--system-prompt") + 1] == "be terse"
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--tools") + 1] == ""
    assert json.loads(argv[argv.index("--settings") + 1]) == {"disableAllHooks": True}
    for flag in ("--safe-mode", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in argv
    assert "classify this" not in argv
    assert stdin == "classify this"
    assert reply.content == '{"label": "x"}'


def test_usage_counts_cache_reads_and_writes_as_input() -> None:
    message = parse_reply(0, _envelope("ok"), "")

    assert message.usage_metadata is not None
    assert message.usage_metadata["input_tokens"] == 115
    assert message.usage_metadata["output_tokens"] == 7
    assert message.usage_metadata["input_token_details"] == {"cache_read": 100, "cache_creation": 5}


def test_retry_feedback_reaches_the_single_turn_prompt() -> None:
    system, prompt = split_messages(
        [SystemMessage("sys"), HumanMessage("first"), AIMessage("bad answer"), HumanMessage("fix it")]
    )

    assert system == "sys"
    assert prompt == "first\n\nYour previous answer:\nbad answer\n\nfix it"


def test_missing_login_is_reported_as_such() -> None:
    with pytest.raises(ClaudeCliError, match="not logged in"):
        parse_reply(1, "Not logged in · Please run /login", "")


@pytest.mark.parametrize(
    ("rc", "out", "err"),
    [
        (2, "", "unknown option --tools"),
        (0, "plain text, not an envelope", ""),
        (1, _envelope("rate limited", is_error=True), ""),
        (0, json.dumps({"is_error": False, "subtype": "error_max_turns"}), ""),
    ],
)
def test_cli_failures_raise(rc: int, out: str, err: str) -> None:
    with pytest.raises(ClaudeCliError):
        parse_reply(rc, out, err)


async def test_a_hung_cli_times_out() -> None:
    async def hang(argv: list[str], stdin: str) -> tuple[int, str, str]:
        await asyncio.sleep(10)
        return 0, "", ""

    chat = ChatClaudeCli(model="sonnet", timeout_s=0.01, runner=hang)
    with pytest.raises(TimeoutError):
        await chat.ainvoke([HumanMessage("hi")])


async def test_structured_call_through_the_cli_retries_invalid_json() -> None:
    cli = FakeCli((0, _envelope("not json"), ""), (0, _envelope('Here: {"label": "risk"}'), ""))
    client = LangChainClient(
        profile=CLAUDE_CLI,
        factory=lambda model, _: ChatClaudeCli(model=model, runner=cli),
        metrics=llm_metrics("platform_llm_test_claude_cli"),
    )

    result = await client.structured_call(
        system="sys", user="event", tool_name="label", input_schema=SCHEMA, model="sonnet", max_tokens=256
    )

    assert result.data == {"label": "risk"}
    assert result.cost_usd == 0  # a model alias has no price: subscription usage
    assert result.input_tokens == 230 and result.output_tokens == 14
    first_prompt, retry_prompt = cli.calls[0][1], cli.calls[1][1]
    assert '"required": ["label"]' in first_prompt
    assert "did not match the required JSON schema" in retry_prompt
