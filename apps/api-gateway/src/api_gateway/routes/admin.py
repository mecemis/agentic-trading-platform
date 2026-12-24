"""Admin control API endpoints.

The admin API is the operator's control plane for the crypto trading platform.
All endpoints proxy to the appropriate downstream service and publish audit
events to NATS for the audit trail.

The gateway does not authenticate its callers; downstream calls carry the
gateway's own service token (see ``api_gateway.service_auth``) and every
action is logged and published as an ``audit.admin.*`` event. Actions are
attributed to the configured operator (``API_GATEWAY_OPERATOR_NAME``), never
to a name the caller supplies.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, status
from fastapi import Path as PathParam
from pydantic import BaseModel, ConfigDict, Field

from api_gateway.config import ApiGatewaySettings
from api_gateway.service_urls import ServiceURLs
from platform_config import get_clock, get_nats
from platform_events.envelope import EventEnvelope
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None
_operator: str = ApiGatewaySettings.model_fields["operator_name"].default

# Audit target of the research-control action: the service it reconfigures.
_RESEARCH_TARGET = "llm-research"

# What a downstream /health may answer when it is up ("healthy" predates the shared helper).
_HEALTHY = frozenset({"ok", "healthy"})

# Default timeout for downstream service calls (seconds)
_DOWNSTREAM_TIMEOUT = 10.0


def init_admin_routes(
    urls: ServiceURLs,
    http_client: httpx.AsyncClient,
    *,
    operator_name: str | None = None,
) -> None:
    """Initialize admin route dependencies. Called once at startup."""
    global _urls, _http_client, _operator  # noqa: PLW0603
    _urls = urls
    _http_client = http_client
    _operator = operator_name or ApiGatewaySettings.model_fields["operator_name"].default


def _get_client() -> httpx.AsyncClient:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    return _http_client


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class KillSwitchActivateRequest(BaseModel):
    """Request to activate the global kill switch."""

    reason: str = Field(min_length=1, description="Reason for activating kill switch")
    environment: str = Field(default="paper", description="Trading environment")


class KillSwitchDeactivateRequest(BaseModel):
    """Request to deactivate the global kill switch."""

    environment: str = Field(default="paper", description="Trading environment")


class MaintenanceRequest(BaseModel):
    """Request to toggle maintenance mode."""

    active: bool = Field(description="Whether maintenance mode should be active")
    environment: str = Field(default="paper", description="Trading environment")


class RiskMultiplierRequest(BaseModel):
    """Request to set global risk multiplier."""

    multiplier: float = Field(gt=0.0, le=2.0, description="Risk multiplier (0.0-2.0)")
    environment: str = Field(default="paper", description="Trading environment")


class SymbolToggleRequest(BaseModel):
    """Request to disable or re-enable a trading symbol."""

    symbol: str = Field(min_length=1, description="Symbol to toggle")
    environment: str = Field(default="paper", description="Trading environment")


class PaperResetRequest(BaseModel):
    """Request to reset paper trading account."""

    environment: str = Field(default="paper", description="Trading environment")


class ResearchControlRequest(BaseModel):
    """Request to update the LLM research service control (on/off + backend + model)."""

    enabled: bool | None = Field(default=None, description="Enable/disable the research cycle")
    model: str | None = Field(default=None, description="Switch the LLM model (must be allow-listed)")
    backend: str | None = Field(default=None, description="Switch the AI backend (ollama / anthropic / openai / cli)")


#: Same rule as ``platform_llm.custom_sources.NAME_PATTERN``; checked here so a
#: malformed name never reaches the research service.
_SOURCE_NAME_PATTERN = r"^[a-z][a-z0-9-]{1,31}$"


#: AI job names are lower-case words joined by underscores (``task_llm.TASKS``).
_TASK_NAME_PATTERN = r"^[a-z][a-z_]{1,31}$"


class TaskLlmRequest(BaseModel):
    """One AI job's own source and model; ``backend: null`` returns it to the general choice."""

    model_config = ConfigDict(extra="forbid")

    backend: str | None = Field(default=None, max_length=32, description="Source name, or null for the general choice")
    model: str | None = Field(default=None, max_length=200, description="Model; null takes the source's default")


class LlmSourceRequest(BaseModel):
    """An OpenAI-compatible API to offer as an AI source. No key: see below.

    Extra fields are captured, not echoed: a request that carries one (an
    ``api_key`` sent by mistake) is refused by name only, so the value is
    neither forwarded nor written back into an error message or a log.
    """

    model_config = ConfigDict(extra="allow")

    base_url: str = Field(max_length=300, description="OpenAI-compatible base URL, e.g. https://api.groq.com/openai/v1")
    models: list[str] = Field(min_length=1, max_length=20, description="Models this source may serve")
    structured_output: str = Field(default="json_schema", description="json_schema, or prompt for servers without it")


# ---------------------------------------------------------------------------
# Response model
# ---------------------------------------------------------------------------


class AdminActionResponse(BaseModel):
    """Standard response for admin actions."""

    action_id: str = Field(description="Unique identifier for this admin action")
    action: str = Field(description="Action performed")
    status: str = Field(description="Result status")
    timestamp: str = Field(description="ISO-format timestamp")
    details: dict[str, Any] = Field(default_factory=dict, description="Action-specific details")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_response(
    action: str,
    action_status: str,
    details: dict[str, Any] | None = None,
) -> AdminActionResponse:
    """Build a standard admin action response with a unique action ID."""
    from platform_events.envelope import _uuid7_hex

    clock = get_clock()
    return AdminActionResponse(
        action_id=_uuid7_hex(),
        action=action,
        status=action_status,
        timestamp=clock.now().isoformat(),
        details=details or {},
    )


def _publish_audit(
    action: str,
    actor: str,
    target: str | None,
    payload: dict[str, Any],
    environment: str = "paper",
) -> None:
    """Publish an audit event for an admin action. Fire-and-forget."""
    try:
        envelope = EventEnvelope.create(
            event_type=f"audit.admin.{action}",
            source="api-gateway",
            environment=environment,  # type: ignore[arg-type]
            payload=payload,
            metadata={"actor": actor, "target": target or ""},
        )
        bus = get_nats()
        asyncio.create_task(bus.publish_event(f"audit.admin.{action}", envelope))
    except Exception as exc:
        logger.warning(
            "audit_publish_failed",
            action=action,
            error=str(exc),
        )


async def _forward_request(
    method: str,
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> Any:
    """Forward a request to a downstream service and return its parsed JSON (object or array)."""
    client = _get_client()
    try:
        response = await client.request(
            method,
            url,
            json=json_body,
            params=params,
            timeout=_DOWNSTREAM_TIMEOUT,
        )
        response.raise_for_status()
        return response.json()
    except httpx.TimeoutException as exc:
        logger.error("downstream_timeout", url=url, method=method)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=f"Downstream service timeout: {url}",
        ) from exc
    except httpx.HTTPStatusError as exc:
        logger.error(
            "downstream_error",
            url=url,
            method=method,
            status_code=exc.response.status_code,
            body=exc.response.text[:500],
        )
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=f"Downstream service error: {exc.response.text[:200]}",
        ) from exc
    except httpx.HTTPError as exc:
        logger.error(
            "downstream_connection_error",
            url=url,
            method=method,
            error=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Cannot reach downstream service: {url}",
        ) from exc


# ---------------------------------------------------------------------------
# Kill switch endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/kill-switch",
    response_model=AdminActionResponse,
    summary="Activate global kill switch",
    description="Activates the kill switch. ALL trade intents will be rejected.",
)
async def activate_kill_switch(body: KillSwitchActivateRequest) -> AdminActionResponse:
    """Activate the global kill switch via risk-engine-svc."""
    result = await _forward_request(
        "POST",
        f"{_urls.risk_engine}/api/v1/risk/kill-switch",
        json_body={
            "reason": body.reason,
            "activated_by": _operator,
            "environment": body.environment,
        },
    )

    _publish_audit(
        action="kill_switch_activated",
        actor=_operator,
        target=body.environment,
        payload={
            "reason": body.reason,
            "environment": body.environment,
            "downstream_result": result,
        },
        environment=body.environment,
    )

    logger.info(
        "kill_switch_activated",
        activated_by=_operator,
        reason=body.reason,
        environment=body.environment,
    )

    return _build_response(
        action="kill_switch_activated",
        action_status="activated",
        details=result,
    )


@router.delete(
    "/kill-switch",
    response_model=AdminActionResponse,
    summary="Deactivate global kill switch",
    description="Deactivates the kill switch. Normal trading resumes.",
)
async def deactivate_kill_switch(
    body: KillSwitchDeactivateRequest,
) -> AdminActionResponse:
    """Deactivate the global kill switch via risk-engine-svc."""
    result = await _forward_request(
        "DELETE",
        f"{_urls.risk_engine}/api/v1/risk/kill-switch",
        params={"environment": body.environment, "released_by": _operator},
    )

    _publish_audit(
        action="kill_switch_deactivated",
        actor=_operator,
        target=body.environment,
        payload={
            "environment": body.environment,
            "downstream_result": result,
        },
        environment=body.environment,
    )

    logger.info("kill_switch_deactivated", environment=body.environment)

    return _build_response(
        action="kill_switch_deactivated",
        action_status="deactivated",
        details=result,
    )


# ---------------------------------------------------------------------------
# Maintenance mode
# ---------------------------------------------------------------------------


@router.post(
    "/maintenance",
    response_model=AdminActionResponse,
    summary="Toggle maintenance mode",
    description="Enables or disables maintenance mode. New positions blocked when active.",
)
async def toggle_maintenance(body: MaintenanceRequest) -> AdminActionResponse:
    """Toggle maintenance mode via risk-engine-svc."""
    result = await _forward_request(
        "POST",
        f"{_urls.risk_engine}/api/v1/risk/maintenance",
        json_body={
            "active": body.active,
            "environment": body.environment,
        },
    )

    action = "maintenance_enabled" if body.active else "maintenance_disabled"
    _publish_audit(
        action=action,
        actor=_operator,
        target=body.environment,
        payload={
            "active": body.active,
            "environment": body.environment,
            "downstream_result": result,
        },
        environment=body.environment,
    )

    logger.info(action, environment=body.environment)

    return _build_response(
        action=action,
        action_status="enabled" if body.active else "disabled",
        details=result,
    )


# ---------------------------------------------------------------------------
# Risk multiplier
# ---------------------------------------------------------------------------


@router.put(
    "/risk-multiplier",
    response_model=AdminActionResponse,
    summary="Set global risk multiplier",
    description="Set the global risk multiplier (0.0 to 2.0). <1.0 tightens, >1.0 loosens.",
)
async def set_risk_multiplier(body: RiskMultiplierRequest) -> AdminActionResponse:
    """Set the global risk multiplier via risk-engine-svc."""
    result = await _forward_request(
        "PUT",
        f"{_urls.risk_engine}/api/v1/risk/multiplier",
        json_body={
            "multiplier": body.multiplier,
            "environment": body.environment,
        },
    )

    _publish_audit(
        action="risk_multiplier_set",
        actor=_operator,
        target=body.environment,
        payload={
            "multiplier": body.multiplier,
            "environment": body.environment,
            "downstream_result": result,
        },
        environment=body.environment,
    )

    logger.info(
        "risk_multiplier_set",
        multiplier=body.multiplier,
        environment=body.environment,
    )

    return _build_response(
        action="risk_multiplier_set",
        action_status="updated",
        details=result,
    )


# ---------------------------------------------------------------------------
# Symbol disable/enable
# ---------------------------------------------------------------------------


@router.post(
    "/disable-symbol",
    response_model=AdminActionResponse,
    summary="Disable trading for a symbol",
    description="Block a symbol from trading. All intents for this symbol will be rejected.",
)
async def disable_symbol(body: SymbolToggleRequest) -> AdminActionResponse:
    """Disable trading for a symbol via risk-engine-svc."""
    result = await _forward_request(
        "POST",
        f"{_urls.risk_engine}/api/v1/risk/disable-symbol",
        json_body={
            "symbol": body.symbol,
            "environment": body.environment,
        },
    )

    _publish_audit(
        action="symbol_disabled",
        actor=_operator,
        target=body.symbol,
        payload={
            "symbol": body.symbol,
            "environment": body.environment,
            "downstream_result": result,
        },
        environment=body.environment,
    )

    logger.info(
        "symbol_disabled",
        symbol=body.symbol,
        environment=body.environment,
    )

    return _build_response(
        action="symbol_disabled",
        action_status="disabled",
        details=result,
    )


@router.delete(
    "/disable-symbol",
    response_model=AdminActionResponse,
    summary="Re-enable trading for a symbol",
    description="Re-enable a previously disabled symbol for trading.",
)
async def enable_symbol(body: SymbolToggleRequest) -> AdminActionResponse:
    """Re-enable trading for a symbol via risk-engine-svc."""
    result = await _forward_request(
        "DELETE",
        f"{_urls.risk_engine}/api/v1/risk/disable-symbol",
        json_body={
            "symbol": body.symbol,
            "environment": body.environment,
        },
    )

    _publish_audit(
        action="symbol_enabled",
        actor=_operator,
        target=body.symbol,
        payload={
            "symbol": body.symbol,
            "environment": body.environment,
            "downstream_result": result,
        },
        environment=body.environment,
    )

    logger.info(
        "symbol_enabled",
        symbol=body.symbol,
        environment=body.environment,
    )

    return _build_response(
        action="symbol_enabled",
        action_status="enabled",
        details=result,
    )


# ---------------------------------------------------------------------------
# Strategy management
# ---------------------------------------------------------------------------


@router.post(
    "/retire-strategy/{strategy_id}",
    response_model=AdminActionResponse,
    summary="Retire a strategy",
    description="Retire a strategy, removing it from active trading permanently.",
)
async def retire_strategy(strategy_id: str) -> AdminActionResponse:
    """Retire a strategy via strategy-registry-svc."""
    result = await _forward_request(
        "POST",
        f"{_urls.strategy_registry}/api/v1/strategies/{strategy_id}/retire",
    )

    _publish_audit(
        action="strategy_retired",
        actor=_operator,
        target=strategy_id,
        payload={
            "strategy_id": strategy_id,
            "downstream_result": result,
        },
    )

    logger.info("strategy_retired", strategy_id=strategy_id)

    return _build_response(
        action="strategy_retired",
        action_status="retired",
        details=result,
    )


@router.post(
    "/pause-strategy/{strategy_id}",
    response_model=AdminActionResponse,
    summary="Pause (deactivate) a strategy",
    description="Pause a strategy by setting is_active=False.",
)
async def pause_strategy(strategy_id: str) -> AdminActionResponse:
    """Pause a strategy via strategy-registry-svc PATCH."""
    result = await _forward_request(
        "PATCH",
        f"{_urls.strategy_registry}/api/v1/strategies/{strategy_id}",
        json_body={"is_active": False},
    )

    _publish_audit(
        action="strategy_paused",
        actor=_operator,
        target=strategy_id,
        payload={
            "strategy_id": strategy_id,
            "downstream_result": result,
        },
    )

    logger.info("strategy_paused", strategy_id=strategy_id)

    return _build_response(
        action="strategy_paused",
        action_status="paused",
        details=result,
    )


@router.post(
    "/resume-strategy/{strategy_id}",
    response_model=AdminActionResponse,
    summary="Resume a strategy",
    description="Resume a previously paused strategy by setting is_active=True.",
)
async def resume_strategy(strategy_id: str) -> AdminActionResponse:
    """Resume a strategy via strategy-registry-svc PATCH."""
    result = await _forward_request(
        "PATCH",
        f"{_urls.strategy_registry}/api/v1/strategies/{strategy_id}",
        json_body={"is_active": True},
    )

    _publish_audit(
        action="strategy_resumed",
        actor=_operator,
        target=strategy_id,
        payload={
            "strategy_id": strategy_id,
            "downstream_result": result,
        },
    )

    logger.info("strategy_resumed", strategy_id=strategy_id)

    return _build_response(
        action="strategy_resumed",
        action_status="resumed",
        details=result,
    )


# ---------------------------------------------------------------------------
# Paper trading reset
# ---------------------------------------------------------------------------


#: Registry page size and page cap when listing approved strategies to pause.
_RESET_PAGE_LIMIT = 200
_RESET_MAX_PAGES = 20


async def _pause_approved_strategies() -> list[str]:
    """Pause every approved, active strategy (the ones the runner trades); their ids."""
    paused: list[str] = []
    for page in range(1, _RESET_MAX_PAGES + 1):
        body = await _forward_request(
            "GET",
            f"{_urls.strategy_registry}/api/v1/strategies/",
            params={"stage": "approved", "page": page, "limit": _RESET_PAGE_LIMIT},
        )
        items = body.get("items") or []
        for strategy in items:
            if strategy.get("is_active"):
                strategy_id = str(strategy["strategy_id"])
                await _forward_request(
                    "PATCH",
                    f"{_urls.strategy_registry}/api/v1/strategies/{strategy_id}",
                    json_body={"is_active": False},
                )
                paused.append(strategy_id)
        if not items or page * _RESET_PAGE_LIMIT >= int(body.get("total", 0)):
            break
    return paused


def _outcome(result: Any) -> dict[str, Any]:
    if isinstance(result, BaseException):
        detail = getattr(result, "detail", None) or str(result)
        return {"error": str(detail)}
    return result if isinstance(result, dict) else {"result": result}


@router.post(
    "/reset-paper",
    response_model=AdminActionResponse,
    summary="Reset paper trading account",
    description=(
        "Start the paper account over: pause approved strategies, clear paper "
        "execution and the portfolio, reset the risk book at the new equity "
        "(operator stops are kept) and clear the runner's tracked positions."
    ),
)
async def reset_paper(body: PaperResetRequest) -> AdminActionResponse:
    """Pause, reset both books, reset the risk book, clear the runner; each step reported.

    Every step runs even when an earlier one failed, except the risk reset,
    which needs the portfolio's new equity: without it the risk book is left
    alone and reported failed rather than reset to a guessed figure.
    """
    environment = body.environment
    paused: list[str] = []
    try:
        paused = await _pause_approved_strategies()
        pause_result: Any = {"paused": paused}
    except Exception as exc:
        pause_result = exc

    books: tuple[Any, Any] = await asyncio.gather(
        _forward_request("POST", f"{_urls.paper_execution}/api/v1/paper/reset", json_body={"environment": environment}),
        _forward_request(
            "POST", f"{_urls.portfolio_state}/api/v1/portfolio/reset", json_body={"environment": environment}
        ),
        return_exceptions=True,
    )
    paper_result, portfolio_result = books

    equity = None if isinstance(portfolio_result, BaseException) else portfolio_result.get("initial_equity")
    risk_result: Any
    if equity is None:
        risk_result = RuntimeError("skipped: the portfolio reset reported no equity")
    else:
        try:
            risk_result = await _forward_request(
                "POST",
                f"{_urls.risk_engine}/api/v1/risk/state/reset",
                json_body={"environment": environment, "equity": float(equity)},
            )
        except Exception as exc:
            risk_result = exc

    try:
        runner_result: Any = await _forward_request("POST", f"{_urls.strategy_runner}/api/v1/runner/barriers/clear")
    except Exception as exc:
        runner_result = exc

    results = {
        "strategies": pause_result,
        "paper_execution": paper_result,
        "portfolio_state": portfolio_result,
        "risk_engine": risk_result,
        "strategy_runner": runner_result,
    }
    failed = [name for name, result in results.items() if isinstance(result, BaseException)]
    combined_status = "partial_failure" if failed else "reset_complete"
    details: dict[str, Any] = {name: _outcome(result) for name, result in results.items()}
    details["paused_strategies"] = paused

    _publish_audit(
        action="paper_reset",
        actor=_operator,
        target=environment,
        payload={"environment": environment, **details, "failed_steps": failed},
        environment=environment,
    )
    logger.info("paper_reset", environment=environment, status=combined_status, failed_steps=failed)
    return _build_response(action="paper_reset", action_status=combined_status, details=details)


# ---------------------------------------------------------------------------
# Aggregated platform status
# ---------------------------------------------------------------------------


@router.get(
    "/status",
    response_model=AdminActionResponse,
    summary="Aggregated platform status",
    description="Get aggregated status from all core services.",
)
async def get_platform_status() -> AdminActionResponse:
    """Query health endpoints of all core services and return combined status."""
    # Every downstream the gateway knows, as /system/health pings.
    services = {name: getattr(_urls, name) for name in ServiceURLs.model_fields}

    async def _check_health(name: str, base_url: str) -> dict[str, Any]:
        try:
            client = _get_client()
            resp = await client.get(
                f"{base_url}/health",
                timeout=5.0,
            )
            resp.raise_for_status()
            data = resp.json()
            # Liveness reports "ok"; spreading it over "healthy" made every
            # fully healthy platform read as degraded.
            reported = str(data.get("status", "ok"))
            return {**data, "service": name, "status": "healthy" if reported in _HEALTHY else reported}
        except Exception as exc:
            return {"service": name, "status": "unhealthy", "error": str(exc)}

    tasks = [_check_health(name, url) for name, url in services.items()]
    results = await asyncio.gather(*tasks)

    service_statuses = {r["service"]: r for r in results}
    all_healthy = all(r["status"] == "healthy" for r in results)

    return _build_response(
        action="platform_status",
        action_status="healthy" if all_healthy else "degraded",
        details={"services": service_statuses},
    )


# ---------------------------------------------------------------------------
# LLM research service control (advisory, shadow-only)
# ---------------------------------------------------------------------------


@router.get(
    "/research/control",
    summary="Get LLM research control state",
    description="Current on/off + model of the advisory research service, plus the allow-list.",
)
async def get_research_control() -> Any:
    """Proxy the research service's current control state to the dashboard."""
    return await _forward_request("GET", f"{_urls.llm_research}/control")


@router.post(
    "/research/control",
    summary="Set LLM research control (on/off + model)",
    description="Enable/disable the advisory research service or switch its model (allow-listed).",
)
async def set_research_control(body: ResearchControlRequest) -> Any:
    """Proxy a control update to the research service + audit it."""
    payload = body.model_dump(exclude_none=True)
    result = await _forward_request(
        "POST",
        f"{_urls.llm_research}/control",
        json_body=payload,
    )
    _publish_audit(
        action="research_control_set",
        actor=_operator,
        target=_RESEARCH_TARGET,
        payload={"request": payload, "downstream_result": result},
        environment="shadow",
    )
    logger.info("research_control_set", **payload)
    return result


@router.get(
    "/research/tasks",
    summary="List the AI jobs and the source and model each runs on",
    description="News labelling, each analysis, strategy drafts and the advisor, with their own pick if any.",
)
async def list_research_tasks() -> Any:
    return await _forward_request("GET", f"{_urls.llm_research}/control/tasks")


@router.put(
    "/research/tasks/{task}",
    summary="Set or clear one AI job's source and model",
    description="Give a job its own source and model, or send backend null to follow the general choice.",
)
async def set_research_task(body: TaskLlmRequest, task: str = PathParam(pattern=_TASK_NAME_PATTERN)) -> Any:
    payload = body.model_dump()
    result = await _forward_request("PUT", f"{_urls.llm_research}/control/tasks/{task}", json_body=payload)
    _publish_audit(
        action="research_task_llm_set",
        actor=_operator,
        target=task,
        payload={"request": payload},
        environment="shadow",
    )
    logger.info("research_task_llm_set", task=task, backend=body.backend, model=body.model)
    return result


@router.get(
    "/research/sources",
    summary="List operator-added LLM sources",
    description="OpenAI-compatible APIs added from the dashboard, with the env variable each key is read from.",
)
async def list_research_sources() -> Any:
    return await _forward_request("GET", f"{_urls.llm_research}/sources")


@router.put(
    "/research/sources/{name}",
    summary="Add or edit an LLM source",
    description=(
        "Offer an OpenAI-compatible API as an AI source. The key is never sent here: the research "
        "service reads it from LLM_KEY_<NAME> in its environment."
    ),
)
async def put_research_source(
    body: LlmSourceRequest,
    name: str = PathParam(pattern=_SOURCE_NAME_PATTERN),
) -> Any:
    if body.model_extra:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"unknown fields: {sorted(body.model_extra)}; keys belong in the research service's environment",
        )
    payload = body.model_dump(exclude={*(body.model_extra or {})})
    result = await _forward_request("PUT", f"{_urls.llm_research}/sources/{name}", json_body=payload)
    _publish_audit(
        action="llm_source_saved",
        actor=_operator,
        target=name,
        payload={"request": payload},
        environment="shadow",
    )
    logger.info("llm_source_saved", name=name, base_url=body.base_url)
    return result


@router.delete(
    "/research/sources/{name}",
    summary="Delete an LLM source",
    description="Remove an operator-added source; the active source cannot be deleted (409).",
)
async def delete_research_source(name: str = PathParam(pattern=_SOURCE_NAME_PATTERN)) -> Any:
    result = await _forward_request("DELETE", f"{_urls.llm_research}/sources/{name}")
    _publish_audit(action="llm_source_deleted", actor=_operator, target=name, payload={}, environment="shadow")
    logger.info("llm_source_deleted", name=name)
    return result


# ---------------------------------------------------------------------------
# Operator identity
# ---------------------------------------------------------------------------


@router.get(
    "/operator",
    summary="Operator the gateway acts for",
    description="The configured operator name admin actions and audit events are attributed to.",
)
async def get_operator() -> dict[str, str]:
    """Report the configured operator so the dashboard can show who it acts as."""
    return {"name": _operator}
