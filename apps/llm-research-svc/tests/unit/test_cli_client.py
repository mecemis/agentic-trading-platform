"""Unit tests for the Claude CLI LLM client (injected runner, no subprocess)."""

from __future__ import annotations

import pytest
from llm_research_svc.llm.cli_client import ClaudeCliClient, _extract_json


def _schema() -> dict:
    return {"type": "object", "properties": {"confidence": {"type": "number"}}}


async def _call(client: ClaudeCliClient):
    return await client.structured_call(
        system="sys",
        user="usr",
        tool_name="classify",
        input_schema=_schema(),
        model="haiku",
        max_tokens=256,
    )


def test_extract_json_tolerates_prose_and_fences():
    assert _extract_json('{"a": 1}') == {"a": 1}
    assert _extract_json('Sure!\n```json\n{"a": 1, "b": 2}\n```\nDone') == {"a": 1, "b": 2}
    with pytest.raises(ValueError):
        _extract_json("no json here")


async def test_structured_call_parses_cli_stdout():
    captured: dict = {}

    async def runner(argv):  # noqa: ANN001
        captured["argv"] = argv
        return (0, 'here you go: {"confidence": 0.7}', "")

    result = await _call(ClaudeCliClient(runner=runner))

    assert result.data == {"confidence": 0.7}
    assert result.model_id == "haiku"
    # Invokes `claude -p <prompt> --model haiku`
    assert captured["argv"][0] == "claude"
    assert "-p" in captured["argv"]
    assert "--model" in captured["argv"] and "haiku" in captured["argv"]


async def test_nonzero_exit_raises():
    async def runner(argv):  # noqa: ANN001
        return (1, "", "boom")

    with pytest.raises(RuntimeError, match="claude CLI exited 1"):
        await _call(ClaudeCliClient(runner=runner))


async def test_custom_cli_path_is_used():
    async def runner(argv):  # noqa: ANN001
        return (0, '{"confidence": 0.5}', "")

    client = ClaudeCliClient(cli_path="/opt/claude", runner=runner)
    result = await _call(client)
    assert result.data == {"confidence": 0.5}


@pytest.mark.asyncio
async def test_an_unauthenticated_cli_says_so_instead_of_failing_blankly():
    """The CLI prints "Not logged in" on STDOUT and exits 1 with stderr EMPTY.
    Reporting stderr alone produced "claude CLI exited 1: " with no reason,
    which is how an ordinary auth problem read as a bug in the analysis."""

    async def _runner(_argv):
        return (1, "Not logged in \u00b7 Please run /login", "")

    client = ClaudeCliClient(runner=_runner)
    with pytest.raises(RuntimeError) as excinfo:
        await _call(client)

    message = str(excinfo.value)
    assert "not authenticated" in message
    # The actionable part: two credential copies, and the stale one wins
    # wherever it is reachable — not a broken install and not a lost login.
    assert "keychain" in message
    assert "credentials.json" in message


@pytest.mark.asyncio
async def test_a_non_auth_failure_still_reports_what_the_cli_said():
    async def _runner(_argv):
        return (2, "", "model 'nope' is not available")

    client = ClaudeCliClient(runner=_runner)
    with pytest.raises(RuntimeError, match="model 'nope' is not available"):
        await _call(client)


@pytest.mark.asyncio
async def test_a_failure_printed_only_on_stdout_is_not_swallowed():
    async def _runner(_argv):
        return (1, "something went wrong upstream", "")

    client = ClaudeCliClient(runner=_runner)
    with pytest.raises(RuntimeError, match="something went wrong upstream"):
        await _call(client)
