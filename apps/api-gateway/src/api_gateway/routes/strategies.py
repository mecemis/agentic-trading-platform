"""Create a strategy from the dashboard, from a family template.

The form offers the families in ``platform_strategies.families``. A submitted
strategy is checked against its template here, before anything reaches the
registry; the bounds and regimes come from the template, not the caller. The
strategy starts at ``proposed``: this route sets no stage, and the registry
fixes a strategy's parameters once it moves on, so what the promotion gates
judge is what trades.

Advancing and approving go to promotion-svc: the dashboard names a backtest
run and nothing else, and promotion-svc reads the run itself, runs the gates
and records the stage in the registry. The gateway never writes a stage.

Like the admin routes, the gateway authenticates no caller: the downstream call
carries the gateway's service token, the actor is the configured operator, and
every change is published as ``audit.admin.strategy_<action>``.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, Path, status
from platform_strategies.families import (
    FAMILY_TEMPLATES,
    STRATEGY_INTERVALS,
    get_template,
    parameter_bounds,
    validate_parameters,
)
from pydantic import BaseModel, ConfigDict, Field

from api_gateway.config import ApiGatewaySettings
from api_gateway.service_urls import ServiceURLs
from platform_config import get_nats
from platform_events.envelope import EventEnvelope
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/strategies", tags=["strategies"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None
_operator: str = ApiGatewaySettings.model_fields["operator_name"].default

_DOWNSTREAM_TIMEOUT = 10.0
#: A model drafting a strategy can take a while (CLI backends especially).
_DRAFT_TIMEOUT = 120.0
#: Largest share of capital a dashboard-created strategy may ask for.
MAX_ALLOCATION_PCT = 25.0
_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
StrategyId = Path(..., pattern=_ID_PATTERN)


def init_strategy_routes(
    urls: ServiceURLs,
    http_client: httpx.AsyncClient,
    *,
    operator_name: str | None = None,
) -> None:
    """Initialize the route dependencies. Called once at startup."""
    global _urls, _http_client, _operator  # noqa: PLW0603
    _urls = urls
    _http_client = http_client
    _operator = operator_name or ApiGatewaySettings.model_fields["operator_name"].default


class NewStrategyRequest(BaseModel):
    """A strategy built from a family template. Unknown fields (a stage) are refused."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    strategy_id: str = Field(pattern=r"^[a-z][a-z0-9-]{2,63}$", description="e.g. my-momentum-v1")
    name: str = Field(min_length=1, max_length=120)
    family: str = Field(min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=2000)  # a draft keeps the text it came from
    parameters: dict[str, Any]
    symbol: str = Field(pattern=r"^[A-Z0-9]{2,15}-[A-Z0-9]{2,10}$", description="e.g. BTC-USDT")
    interval: str
    max_allocation_pct: float = Field(default=10.0, gt=0, le=MAX_ALLOCATION_PCT)
    #: ``<backend>/<model>`` when the rules came from a model's draft; recorded, never shown as human-written.
    drafted_by: str | None = Field(default=None, pattern=r"^[a-z0-9._:/-]{1,100}$")


@router.get("/templates", summary="Strategy families a user may create, with their parameters")
async def list_templates() -> dict[str, Any]:
    return {
        "templates": [t.as_dict() for t in FAMILY_TEMPLATES.values()],
        "intervals": list(STRATEGY_INTERVALS),
        "max_allocation_pct": MAX_ALLOCATION_PCT,
    }


def _refuse(errors: list[str]) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"errors": errors})


def _registry_body(request: NewStrategyRequest) -> dict[str, Any]:
    template = get_template(request.family)
    if template is None:
        raise _refuse([f"family: no template for {request.family!r}"])
    errors = validate_parameters(request.family, request.parameters)
    if template.described and not (request.description or "").strip():
        errors.append("description: required; it is the text the rules were drafted from")
    if request.drafted_by and not template.described:
        errors.append(f"drafted_by: only a described family is drafted, not {request.family!r}")
    if request.interval not in STRATEGY_INTERVALS:
        errors.append(f"interval: must be one of {', '.join(STRATEGY_INTERVALS)}")
    if errors:
        raise _refuse(errors)
    return {
        "strategy_id": request.strategy_id,
        "name": request.name,
        "family": request.family,
        "description": request.description or template.description,
        "parameters": request.parameters,
        "parameter_bounds": parameter_bounds(request.family),
        "symbols": [request.symbol],
        "intervals": [request.interval],
        "regime_compatibility": list(template.regimes),
        "max_allocation_pct": request.max_allocation_pct,
        "created_by": f"llm-draft:{request.drafted_by}" if request.drafted_by else _operator,
    }


async def _forward(
    method: str, url: str, service: str, body: dict[str, Any] | None = None, timeout: float = _DOWNSTREAM_TIMEOUT
) -> dict[str, Any]:
    """The downstream answer, or its error status and detail passed through."""
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    try:
        response = await _http_client.request(method, url, json=body, timeout=timeout)
    except httpx.TimeoutException as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, detail=f"{service} timed out") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Cannot reach {service}") from exc
    try:
        payload: dict[str, Any] = response.json()
    except ValueError:
        payload = {"detail": response.text[:200]}
    if response.status_code >= 400:
        logger.warning("strategy_call_refused", service=service, status_code=response.status_code)
        raise HTTPException(status_code=response.status_code, detail=payload.get("detail", payload))
    return payload


def _publish_audit(action: str, strategy_id: str, payload: dict[str, Any]) -> None:
    """Fire-and-forget; a failed publish never fails the request."""
    try:
        envelope = EventEnvelope.create(
            event_type=f"audit.admin.{action}",
            source="api-gateway",
            environment="paper",
            payload=payload,
            metadata={"actor": _operator, "target": strategy_id},
        )
        asyncio.create_task(get_nats().publish_event(f"audit.admin.{action}", envelope))
    except Exception as exc:
        logger.warning("audit_publish_failed", action=action, error=str(exc))


class DraftStrategyRequest(BaseModel):
    """A description to draft from; llm-research-svc validates the rest."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=10, max_length=2000)
    language: Literal["en", "tr"] = "en"
    symbol: str | None = Field(default=None, pattern=r"^[A-Z0-9]{2,15}-[A-Z0-9]{2,10}$")
    interval: str | None = Field(default=None, max_length=8)
    backend: str | None = Field(default=None, max_length=24)
    model: str | None = Field(default=None, max_length=64)


@router.get("/draft/backends", summary="AI sources and models the draft window may pick from")
async def draft_backends() -> dict[str, Any]:
    url = f"{_urls.llm_research}/strategy-draft/backends"
    return await _forward("GET", url, "llm-research-svc")


@router.post("/draft", summary="Draft a rules strategy from a description; creates nothing")
async def draft_strategy(request: DraftStrategyRequest) -> dict[str, Any]:
    url = f"{_urls.llm_research}/strategy-draft"
    return await _forward("POST", url, "llm-research-svc", request.model_dump(exclude_none=True), _DRAFT_TIMEOUT)


@router.post("", status_code=status.HTTP_201_CREATED, summary="Create a strategy at proposed, from a template")
async def create_strategy(request: NewStrategyRequest) -> dict[str, Any]:
    body = _registry_body(request)
    created = await _forward("POST", f"{_urls.strategy_registry}/api/v1/strategies/", "the strategy registry", body)
    audited = {key: body[key] for key in ("strategy_id", "family", "parameters", "symbols", "intervals")}
    _publish_audit("strategy_created", request.strategy_id, audited)
    logger.info("strategy_created", strategy_id=request.strategy_id, family=request.family)
    return created


class AdvanceStrategyRequest(BaseModel):
    """The backtest run to judge the next stage on. Evidence and stage are not the caller's to send."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: str = Field(pattern=_ID_PATTERN)


class ApproveStrategyRequest(AdvanceStrategyRequest):
    note: str = Field(min_length=1, max_length=500)


def _promotion_url(strategy_id: str, action: str = "") -> str:
    return f"{_urls.promotion}/api/v1/promotion/strategies/{strategy_id}{action}"


@router.get("/{strategy_id}/promotion", summary="A strategy's stage, next stage and the evidence behind each")
async def promotion_state(strategy_id: str = StrategyId) -> dict[str, Any]:
    return await _forward("GET", _promotion_url(strategy_id), "promotion-svc")


#: Decisions the dashboard shows per strategy.
_RUNNER_DECISIONS = 20


@router.get("/{strategy_id}/runner", summary="The paper runner's recent decisions for an approved strategy")
async def runner_decisions(strategy_id: str = StrategyId) -> dict[str, Any]:
    url = f"{_urls.strategy_runner}/api/v1/runner/decisions?strategy_id={strategy_id}&limit={_RUNNER_DECISIONS}"
    return await _forward("GET", url, "strategy-runner-svc")


class ClosePositionRequest(BaseModel):
    """The position to close; an active strategy would open again, so pausing it is the default."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    symbol: str = Field(pattern=r"^[A-Z0-9]{2,15}-[A-Z0-9]{2,10}$")
    pause_strategy: bool = True


@router.post(
    "/{strategy_id}/close-position", summary="Close the strategy's paper position by hand, through the risk gate"
)
async def close_position(request: ClosePositionRequest, strategy_id: str = StrategyId) -> dict[str, Any]:
    body = {"strategy_id": strategy_id, "symbol": request.symbol, "actor": _operator}
    result = await _forward("POST", f"{_urls.strategy_runner}/api/v1/runner/close", "strategy-runner-svc", body)
    paused = False
    if request.pause_strategy and result.get("verdict") == "approved":
        url = f"{_urls.strategy_registry}/api/v1/strategies/{strategy_id}"
        await _forward("PATCH", url, "the strategy registry", {"is_active": False})
        paused = True
    _publish_audit(
        "position_closed_manually",
        strategy_id,
        {"strategy_id": strategy_id, "symbol": request.symbol, "verdict": result.get("verdict"), "paused": paused},
    )
    return {**result, "paused": paused}


@router.post("/{strategy_id}/advance", summary="Advance a strategy one stage on a backtest run, if the gates pass")
async def advance_strategy(request: AdvanceStrategyRequest, strategy_id: str = StrategyId) -> dict[str, Any]:
    body = {"job_id": request.job_id, "operator": _operator}
    state = await _forward("POST", _promotion_url(strategy_id, "/advance"), "promotion-svc", body)
    _publish_audit(
        "strategy_advanced",
        strategy_id,
        {"strategy_id": strategy_id, "job_id": request.job_id, "stage": state.get("stage")},
    )
    return state


@router.post("/{strategy_id}/approve", summary="Approve a shadow-validated strategy for paper trading")
async def approve_strategy(request: ApproveStrategyRequest, strategy_id: str = StrategyId) -> dict[str, Any]:
    body = {"job_id": request.job_id, "note": request.note, "operator": _operator}
    state = await _forward("POST", _promotion_url(strategy_id, "/approve"), "promotion-svc", body)
    _publish_audit(
        "strategy_approved",
        strategy_id,
        {"strategy_id": strategy_id, "job_id": request.job_id, "stage": state.get("stage"), "note": request.note},
    )
    return state


class SkipGatesBody(BaseModel):
    """Why the operator starts this strategy on paper without the gates, if they say."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    note: str | None = Field(default=None, max_length=500)


@router.post("/{strategy_id}/skip-gates", summary="Start a strategy on paper without the promotion gates")
async def skip_gates(request: SkipGatesBody, strategy_id: str = StrategyId) -> dict[str, Any]:
    body = {"operator": _operator, "note": request.note}
    state = await _forward("POST", _promotion_url(strategy_id, "/skip-gates"), "promotion-svc", body)
    _publish_audit(
        "strategy_gates_skipped",
        strategy_id,
        {"strategy_id": strategy_id, "stage": state.get("stage"), "note": request.note},
    )
    return state


# ---------------------------------------------------------------------------
# Promotion gates: the thresholds of the two steps, edited from Settings
# ---------------------------------------------------------------------------

gates_router = APIRouter(prefix="/api/v1/admin/promotion-gates", tags=["strategies"])

GateStep = Literal["backtested", "approved"]


def _gates_url(stage: str = "") -> str:
    return f"{_urls.promotion}/api/v1/promotion/gates" + (f"/{stage}" if stage else "")


@gates_router.get("", summary="Each step's gate thresholds: saved values, defaults and bounds")
async def promotion_gates() -> dict[str, Any]:
    return await _forward("GET", _gates_url(), "promotion-svc")


@gates_router.put("/{stage}", summary="Save a step's gate thresholds (promotion-svc checks the bounds)")
async def save_promotion_gates(stage: GateStep, values: dict[str, Any]) -> dict[str, Any]:
    view = await _forward("PUT", _gates_url(stage), "promotion-svc", values)
    _publish_audit("promotion_gates_changed", f"promotion-gates:{stage}", {"stage": stage, "values": values})
    return view


@gates_router.delete("/{stage}", summary="Return a step's gate thresholds to the defaults")
async def reset_promotion_gates(stage: GateStep) -> dict[str, Any]:
    view = await _forward("DELETE", _gates_url(stage), "promotion-svc")
    _publish_audit("promotion_gates_reset", f"promotion-gates:{stage}", {"stage": stage})
    return view
