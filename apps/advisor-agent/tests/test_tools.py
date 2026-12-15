"""Read-only tools: GET only, a viewer token, failures reported as data."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from advisor_agent.tools import (
    HEALTH,
    MAX_OUTPUT_CHARS,
    TOOLS,
    ReadOnlyServices,
    ServiceURLs,
    mint_viewer_token,
    tool_named,
)
from platform_security import JWTSettings, decode_access_token

pytestmark = pytest.mark.unit

URLS = ServiceURLs(
    risk_engine="http://risk", paper_execution="http://paper", promotion="http://promo", strategy_registry="http://reg"
)


def _services(handler: httpx.MockTransport, token: str = "tok") -> ReadOnlyServices:
    return ReadOnlyServices(URLS, token=token, transport=handler)


async def test_a_tool_call_is_a_get_with_the_viewer_token() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"kill_switch_active": False})

    output = await _services(httpx.MockTransport(handle)).call(tool_named("risk_state"))

    assert output.ok and '"kill_switch_active": false' in output.text
    assert [(r.method, str(r.url)) for r in seen] == [("GET", "http://risk/api/v1/risk/state")]
    assert seen[0].headers["authorization"] == "Bearer tok"


async def test_a_refusal_by_the_service_is_reported_not_raised() -> None:
    output = await _services(httpx.MockTransport(lambda r: httpx.Response(403, json={"detail": "forbidden"}))).call(
        tool_named("paper_positions")
    )

    assert not output.ok and output.status == 403


async def test_an_unreachable_service_is_reported_not_raised() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    output = await _services(httpx.MockTransport(handle)).call(tool_named("risk_limits"))

    assert not output.ok and output.status is None and "ConnectError" in output.text


async def test_long_outputs_are_cut_to_the_budget() -> None:
    body = {"rows": ["x" * 100] * 200}
    output = await _services(httpx.MockTransport(lambda r: httpx.Response(200, json=body))).call(
        tool_named("strategies")
    )

    assert len(output.text) <= MAX_OUTPUT_CHARS + len("\n[truncated]")
    assert output.text.endswith("[truncated]")


async def test_health_asks_every_configured_service() -> None:
    hosts: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(503 if request.url.host == "paper" else 200)

    output = await _services(httpx.MockTransport(handle)).call(HEALTH)

    assert sorted(hosts) == ["paper", "promo", "reg", "risk"]
    assert "paper_execution: down (503)" in output.text and "risk_engine: up" in output.text


def test_the_client_can_only_read() -> None:
    assert not any(hasattr(ReadOnlyServices, verb) for verb in ("post", "put", "patch", "delete", "request"))
    assert all(tool.path.startswith("/api/v1/") for tool in TOOLS if tool is not HEALTH)


def test_the_minted_token_is_a_viewer_and_nothing_more() -> None:
    settings = JWTSettings(secret="s" * 32)

    token = mint_viewer_token(settings, ttl=timedelta(days=1))

    principal = decode_access_token(token, settings=settings)
    assert principal.roles == ("viewer",) and principal.subject == "advisor-agent"


def test_unknown_tool_names_are_rejected() -> None:
    with pytest.raises(KeyError):
        tool_named("activate_kill_switch")
