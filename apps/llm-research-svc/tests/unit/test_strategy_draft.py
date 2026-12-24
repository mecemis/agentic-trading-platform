"""Drafting a rules strategy from a description: data only, validated, never half-valid.

The model answers in the rules schema plus a name, symbol, interval, what it
had to assume and what it could not express. A reply that fails
``validate_rules`` is sent back once with its problems; a second failure is a
failed draft with the problems listed. Nothing is stored here.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from llm_research_svc.strategy_draft import api as draft_api
from llm_research_svc.strategy_draft.analyzer import StrategyDrafter
from llm_research_svc.strategy_draft.models import DraftRequest
from llm_research_svc.strategy_draft.prompts import system_prompt
from platform_llm.base import MockLLMClient
from platform_strategies.rules import INDICATORS

pytestmark = pytest.mark.unit

RULES: dict[str, Any] = {
    "entry_long": {
        "mode": "all",
        "conditions": [{"left": {"indicator": "return", "period": 2}, "op": ">", "right": {"value": 0.01}}],
    },
    "stop": {"kind": "pct", "value": 0.02},
}


def _reply(rules: dict[str, Any] | None = None, **overrides: Any) -> dict[str, Any]:
    reply = {
        "name": "BTC jump",
        "symbol": "BTC-USDT",
        "interval": "1m",
        "rules": rules if rules is not None else RULES,
        "assumptions": ["a 2% stop, since none was given"],
        "unsupported": ["'last 2 seconds': the shortest window is one closed 1m candle"],
    }
    return {**reply, **overrides}


BAD = {
    **RULES,
    "entry_long": {"mode": "all", "conditions": [{"left": {"indicator": "stoch"}, "op": ">", "right": {"value": 1}}]},
}
REQUEST = DraftRequest(text="buy BTC at market if it rose 1% in the last 2 seconds", language="en")


def _drafter(*replies: dict[str, Any]) -> tuple[StrategyDrafter, MockLLMClient]:
    client = MockLLMClient(responses=list(replies))

    async def resolve(requested: str | None, requested_model: str | None = None) -> tuple[Any, str, str]:
        return client, requested_model or "sonnet", requested or "claude-cli"

    return StrategyDrafter(resolve_backend=resolve), client


async def test_a_valid_reply_becomes_a_draft_with_readable_lines() -> None:
    drafter, client = _drafter(_reply())

    response = await drafter.draft(REQUEST)

    assert response.ok is True
    assert response.draft == {"name": "BTC jump", "symbol": "BTC-USDT", "interval": "1m", "parameters": RULES}
    assert response.lines[0] == "Long when return over 2 bars > 0.01"
    assert response.unsupported == ["'last 2 seconds': the shortest window is one closed 1m candle"]
    assert response.assumptions == ["a 2% stop, since none was given"]
    assert (response.backend, response.model) == ("claude-cli", "sonnet")
    assert len(client.calls) == 1
    assert REQUEST.text in client.calls[0]["user"]


async def test_an_invalid_reply_is_retried_once_then_failed() -> None:
    period_1000 = {
        **RULES,
        "entry_long": {
            "mode": "all",
            "conditions": [{"left": {"indicator": "sma", "period": 1000}, "op": "<", "right": {"indicator": "close"}}],
        },
    }
    drafter, client = _drafter(_reply(BAD), _reply(period_1000))

    response = await drafter.draft(REQUEST)

    assert response.ok is False
    assert response.draft is None
    assert response.lines == []
    assert len(client.calls) == 2
    assert "stoch" in client.calls[1]["user"]  # the retry carries the first reply's problems
    assert any("period" in p for p in response.problems)


async def test_a_corrected_retry_is_accepted() -> None:
    drafter, client = _drafter(_reply(BAD), _reply())

    response = await drafter.draft(REQUEST)

    assert response.ok is True
    assert len(client.calls) == 2


async def test_a_symbol_or_interval_the_user_chose_wins() -> None:
    drafter, _ = _drafter(_reply(symbol="ETH-USDT", interval="1h"))

    response = await drafter.draft(DraftRequest(text=REQUEST.text, language="tr", symbol="BTC-USDT", interval="1m"))

    assert response.draft is not None
    assert (response.draft["symbol"], response.draft["interval"]) == ("BTC-USDT", "1m")
    assert response.lines[0].startswith("Long aç: ")


async def test_a_reply_with_an_unknown_interval_is_not_a_draft() -> None:
    drafter, _ = _drafter(_reply(interval="2s"), _reply(interval="2s"))

    response = await drafter.draft(REQUEST)

    assert response.ok is False
    assert any(p.startswith("interval: ") for p in response.problems)


def test_the_system_prompt_lists_every_indicator() -> None:
    prompt = system_prompt()

    for name in INDICATORS:
        assert f"`{name}`" in prompt, name


def test_the_system_prompt_sets_the_one_minute_floor() -> None:
    prompt = system_prompt().lower()

    assert "one closed 1m candle" in prompt
    assert "20-25 seconds after the candle closes" in prompt
    assert "unsupported" in prompt
    assert "never round" in prompt
    assert "never invent" in prompt


def test_the_route_answers_with_the_draft() -> None:
    drafter, _ = _drafter(_reply())
    draft_api.init_strategy_draft_api(draft_api.StrategyDraftContext(drafter=drafter, allowed_backends=("claude-cli",)))
    app = FastAPI()
    app.include_router(draft_api.router)

    with TestClient(app) as client:
        ok = client.post("/strategy-draft", json={"text": REQUEST.text, "language": "en"})
        short = client.post("/strategy-draft", json={"text": "buy", "language": "en"})
        unknown = client.post("/strategy-draft", json={"text": REQUEST.text, "language": "en", "backend": "nope"})

    assert ok.status_code == 200
    assert ok.json()["ok"] is True
    assert short.status_code == 422
    assert unknown.status_code == 422


def test_the_route_reports_503_without_a_backend() -> None:
    draft_api.init_strategy_draft_api(draft_api.StrategyDraftContext(drafter=None, allowed_backends=()))
    app = FastAPI()
    app.include_router(draft_api.router)

    with TestClient(app) as client:
        response = client.post("/strategy-draft", json={"text": REQUEST.text, "language": "en"})

    assert response.status_code == 503


def test_the_tool_schema_has_no_references_to_resolve() -> None:
    # Ollama (and some other backends) cannot resolve a $ref nested under a property.
    from llm_research_svc.strategy_draft.prompts import tool_schema

    text = json.dumps(tool_schema())

    assert "$ref" not in text
    assert "$defs" not in text
    rules = tool_schema()["properties"]["rules"]
    assert "conditions" in json.dumps(rules["properties"]["entry_long"])


def test_the_system_prompt_shows_worked_examples_of_the_usual_phrasings() -> None:
    prompt = system_prompt()

    # "price above the average" puts the price on the left.
    assert '{"left": {"indicator": "close"}, "op": ">", "right": {"indicator": "sma", "period": 50}}' in prompt
    # "RSI goes above 60" keeps RSI's own period and puts the level on the right.
    assert '{"left": {"indicator": "rsi", "period": 14}, "op": ">", "right": {"value": 60}}' in prompt
    # A window in days on an hourly chart is converted, or reported when it exceeds 500 bars.
    assert "days" in prompt and "500" in prompt


async def test_a_model_picked_in_the_draft_window_is_the_one_called() -> None:
    drafter, client = _drafter(_reply())

    result = await drafter.draft(REQUEST.model_copy(update={"backend": "claude-cli", "model": "opus"}))

    assert result.model == client.calls[0]["model"] == "opus"
