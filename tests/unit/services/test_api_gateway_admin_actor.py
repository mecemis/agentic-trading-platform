"""API gateway admin actions: who did it and to what.

The gateway does not authenticate its callers, so the operator it acts for is
configuration (``API_GATEWAY_OPERATOR_NAME``). Every audit event used to name a
hard-coded "operator" or "admin-operator" with an empty target, so notifications
read "Admin action risk_multiplier_set by operator on -", and the kill switch was
attributed to the gateway's own service identity.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Coroutine
from typing import Any

import httpx
import pytest
from api_gateway.config import ApiGatewaySettings
from api_gateway.routes import admin
from api_gateway.service_urls import ServiceURLs

pytestmark = pytest.mark.unit

_OPERATOR = "alice"


class _RecordingBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []

    def publish_event(self, subject: str, envelope: Any) -> Coroutine[Any, Any, None]:
        self.events.append((subject, envelope))

        async def _done() -> None:
            return None

        return _done()


@pytest.fixture()
def bus(monkeypatch: pytest.MonkeyPatch) -> _RecordingBus:
    recording = _RecordingBus()
    monkeypatch.setattr(admin, "get_nats", lambda: recording)
    return recording


def _wire(requests: list[httpx.Request], *, operator: str | None = _OPERATOR) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"status": "ok"})

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    if operator is None:
        admin.init_admin_routes(ServiceURLs(), http_client)
    else:
        admin.init_admin_routes(ServiceURLs(), http_client, operator_name=operator)


def _run(call: Callable[[], Coroutine[Any, Any, Any]]) -> Any:
    return asyncio.run(call())


def _metadata(bus: _RecordingBus) -> dict[str, Any]:
    assert len(bus.events) == 1
    return dict(bus.events[0][1].metadata)


def test_kill_switch_activation_is_attributed_to_the_configured_operator(bus: _RecordingBus) -> None:
    # Arrange
    requests: list[httpx.Request] = []
    _wire(requests)
    body = admin.KillSwitchActivateRequest(reason="exchange outage", environment="paper")

    # Act
    _run(lambda: admin.activate_kill_switch(body))

    # Assert
    assert json.loads(requests[0].content)["activated_by"] == _OPERATOR
    assert _metadata(bus) == {"actor": _OPERATOR, "target": "paper"}


def test_kill_switch_activation_ignores_a_caller_supplied_name(bus: _RecordingBus) -> None:
    # Arrange: the unauthenticated caller cannot choose who the action is attributed to.
    requests: list[httpx.Request] = []
    _wire(requests)
    body = admin.KillSwitchActivateRequest.model_validate(
        {"reason": "r", "activated_by": "mallory", "environment": "paper"}
    )

    # Act
    _run(lambda: admin.activate_kill_switch(body))

    # Assert
    assert json.loads(requests[0].content)["activated_by"] == _OPERATOR
    assert _metadata(bus)["actor"] == _OPERATOR


def test_kill_switch_release_forwards_the_operator(bus: _RecordingBus) -> None:
    # Arrange
    requests: list[httpx.Request] = []
    _wire(requests)

    # Act
    _run(lambda: admin.deactivate_kill_switch(admin.KillSwitchDeactivateRequest(environment="paper")))

    # Assert
    assert requests[0].url.params["released_by"] == _OPERATOR
    assert _metadata(bus) == {"actor": _OPERATOR, "target": "paper"}


@pytest.mark.parametrize(
    ("call", "target"),
    [
        (lambda: admin.toggle_maintenance(admin.MaintenanceRequest(active=True, environment="paper")), "paper"),
        (lambda: admin.set_risk_multiplier(admin.RiskMultiplierRequest(multiplier=1.0, environment="paper")), "paper"),
        (lambda: admin.disable_symbol(admin.SymbolToggleRequest(symbol="BTC-USDT", environment="paper")), "BTC-USDT"),
        (lambda: admin.enable_symbol(admin.SymbolToggleRequest(symbol="BTC-USDT", environment="paper")), "BTC-USDT"),
        (lambda: admin.retire_strategy("strat-1"), "strat-1"),
        (lambda: admin.pause_strategy("strat-1"), "strat-1"),
        (lambda: admin.resume_strategy("strat-1"), "strat-1"),
        (lambda: admin.reset_paper(admin.PaperResetRequest(environment="paper")), "paper"),
        (lambda: admin.set_research_control(admin.ResearchControlRequest(enabled=False)), "llm-research"),
    ],
)
def test_every_admin_action_names_the_operator_and_its_target(
    bus: _RecordingBus, call: Callable[[], Coroutine[Any, Any, Any]], target: str
) -> None:
    # Arrange
    _wire([])

    # Act
    _run(call)

    # Assert
    actors = {dict(envelope.metadata)["actor"] for _, envelope in bus.events}
    targets = {dict(envelope.metadata)["target"] for _, envelope in bus.events}
    assert actors == {_OPERATOR}
    assert targets == {target}


def test_the_admin_routes_do_not_set_a_strategys_stage() -> None:
    # A stage moves only through promotion-svc (the strategies routes forward a
    # run id to it); the gateway authenticates no caller, so no admin route
    # writes a stage to the registry.
    paths = {getattr(route, "path", "") for route in admin.router.routes}
    assert not any("approve" in path or "promote" in path for path in paths)


def test_operator_endpoint_reports_the_configured_name(bus: _RecordingBus) -> None:
    # Arrange
    _wire([])

    # Act
    body = _run(admin.get_operator)

    # Assert
    assert body == {"name": _OPERATOR}


def test_the_operator_defaults_to_the_setting_default(bus: _RecordingBus) -> None:
    # Arrange
    _wire([], operator=None)

    # Act
    body = _run(admin.get_operator)

    # Assert
    assert body == {"name": ApiGatewaySettings.model_fields["operator_name"].default}


def test_the_operator_name_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("API_GATEWAY_OPERATOR_NAME", "bob")

    # Act
    settings = ApiGatewaySettings()

    # Assert
    assert settings.operator_name == "bob"
