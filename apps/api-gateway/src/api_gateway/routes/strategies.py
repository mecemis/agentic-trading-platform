"""Create a strategy from the dashboard, from a family template.

The form offers the families in ``platform_strategies.families``. A submitted
strategy is checked against its template here, before anything reaches the
registry; the bounds and regimes come from the template, not the caller. The
strategy starts at ``proposed``: this route sets no stage, and the registry
fixes a strategy's parameters once it moves on, so what the promotion gates
judge is what trades.

Like the admin routes, the gateway authenticates no caller: the downstream call
carries the gateway's service token, the actor is the configured operator, and
every creation is published as ``audit.admin.strategy_created``.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, status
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
#: Largest share of capital a dashboard-created strategy may ask for.
MAX_ALLOCATION_PCT = 25.0
_AUDIT_ACTION = "strategy_created"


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
    description: str | None = Field(default=None, max_length=500)
    parameters: dict[str, Any]
    symbol: str = Field(pattern=r"^[A-Z0-9]{2,15}-[A-Z0-9]{2,10}$", description="e.g. BTC-USDT")
    interval: str
    max_allocation_pct: float = Field(default=10.0, gt=0, le=MAX_ALLOCATION_PCT)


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
        "created_by": _operator,
    }


async def _post_to_registry(body: dict[str, Any]) -> dict[str, Any]:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.strategy_registry}/api/v1/strategies/"
    try:
        response = await _http_client.post(url, json=body, timeout=_DOWNSTREAM_TIMEOUT)
    except httpx.TimeoutException as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, detail="Strategy registry timed out") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="Cannot reach the strategy registry") from exc
    try:
        payload: dict[str, Any] = response.json()
    except ValueError:
        payload = {"detail": response.text[:200]}
    if response.status_code >= 400:
        logger.warning("strategy_create_refused", status_code=response.status_code, detail=payload.get("detail"))
        raise HTTPException(status_code=response.status_code, detail=payload.get("detail", payload))
    return payload


def _publish_audit(strategy_id: str, body: dict[str, Any]) -> None:
    """Fire-and-forget; a failed publish never fails the request."""
    try:
        envelope = EventEnvelope.create(
            event_type=f"audit.admin.{_AUDIT_ACTION}",
            source="api-gateway",
            environment="paper",
            payload={key: body[key] for key in ("strategy_id", "family", "parameters", "symbols", "intervals")},
            metadata={"actor": _operator, "target": strategy_id},
        )
        asyncio.create_task(get_nats().publish_event(f"audit.admin.{_AUDIT_ACTION}", envelope))
    except Exception as exc:
        logger.warning("audit_publish_failed", action=_AUDIT_ACTION, error=str(exc))


@router.post("", status_code=status.HTTP_201_CREATED, summary="Create a strategy at proposed, from a template")
async def create_strategy(request: NewStrategyRequest) -> dict[str, Any]:
    body = _registry_body(request)
    created = await _post_to_registry(body)
    _publish_audit(request.strategy_id, body)
    logger.info("strategy_created", strategy_id=request.strategy_id, family=request.family)
    return created
