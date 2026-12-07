"""Operator market-data & backtest operations proxy.

Single entry point for the dashboard's operator-only capabilities. Proxies
``/api/v1/ops/*`` to the owning downstream service (candle backfill →
market-data-svc; backtests → backtest-engine-svc, added later) and publishes an
audit event for every state-changing action.

v1 auth model (locked decision D1): the actor is recorded + audited and the UI
is gated behind the operator role; hard JWT enforcement via
``require_scopes(RUN_BACKFILL/RUN_BACKTEST)`` is defined in platform-security but
deferred — flipping it on is a one-line dependency add here once the dashboard
carries an operator token. No capital/execution path is reachable from here.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, status

from api_gateway.service_urls import ServiceURLs
from platform_config import get_nats
from platform_events.envelope import EventEnvelope
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/ops", tags=["ops"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None
_DOWNSTREAM_TIMEOUT = 15.0


def init_ops_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize ops route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


def _client() -> httpx.AsyncClient:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    return _http_client


def _publish_audit(action: str, actor: str, payload: dict[str, Any]) -> None:
    """Fire-and-forget audit event for an operator ops action."""
    try:
        envelope = EventEnvelope.create(
            event_type=f"audit.ops.{action}",
            source="api-gateway",
            environment="paper",  # ops actions are non-capital; recorded under paper
            payload=payload,
            metadata={"actor": actor},
        )
        asyncio.create_task(get_nats().publish_event(f"audit.ops.{action}", envelope))
    except Exception as exc:  # audit must never break the request
        logger.warning("ops_audit_publish_failed", action=action, error=str(exc))


async def _forward(
    method: str,
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Forward to a downstream service; return (status_code, json). Maps errors."""
    try:
        resp = await _client().request(method, url, json=json_body, params=params, timeout=_DOWNSTREAM_TIMEOUT)
    except httpx.TimeoutException as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, detail=f"Downstream timeout: {url}") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"Cannot reach downstream: {url}") from exc

    try:
        body = resp.json()
    except ValueError:
        body = {"detail": resp.text[:200]}
    return resp.status_code, body


def _passthrough(status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    """Surface downstream 4xx as the same status to the dashboard."""
    if status_code >= 400:
        raise HTTPException(status_code=status_code, detail=body.get("detail", body))
    return body


# ---------------------------------------------------------------------------
# Candle backfill (proxied to market-data-svc)
# ---------------------------------------------------------------------------

_BACKFILL_BASE = "/api/v1/ops/candles"


@router.get("/candles/validate-symbol", summary="Validate a symbol (proxied)")
async def validate_symbol(
    symbol: str = Query(min_length=1), market_type: str = Query(default="perp")
) -> dict[str, Any]:
    code, body = await _forward(
        "GET",
        f"{_urls.market_data}{_BACKFILL_BASE}/validate-symbol",
        params={"symbol": symbol, "market_type": market_type},
    )
    return _passthrough(code, body)


@router.get("/candles/coverage", summary="Local coverage + backfill plan (proxied)")
async def coverage(request: Request) -> dict[str, Any]:
    code, body = await _forward(
        "GET",
        f"{_urls.market_data}{_BACKFILL_BASE}/coverage",
        params=dict(request.query_params),
    )
    return _passthrough(code, body)


@router.post("/candles/backfill", summary="Create or dry-run a backfill job (proxied)", status_code=202)
async def create_backfill(body: dict[str, Any]) -> dict[str, Any]:
    code, result = await _forward("POST", f"{_urls.market_data}{_BACKFILL_BASE}/backfill", json_body=body)
    out = _passthrough(code, result)
    # Audit only a real (confirmed, non-dry-run) job creation.
    if body.get("confirm") and not body.get("dry_run") and not out.get("dry_run", False):
        _publish_audit(
            "candle_backfill_requested",
            actor=str(body.get("requested_by", "operator")),
            payload={
                "symbol": body.get("symbol"),
                "interval": body.get("interval"),
                "exchange": body.get("exchange"),
                "mode": body.get("mode"),
                "job": out.get("job", {}).get("job_id"),
            },
        )
    return out


@router.get("/candles/backfill", summary="List backfill jobs (proxied)")
async def list_backfills(request: Request) -> dict[str, Any]:
    code, body = await _forward(
        "GET", f"{_urls.market_data}{_BACKFILL_BASE}/backfill", params=dict(request.query_params)
    )
    return _passthrough(code, body)


@router.get("/candles/backfill/{job_id}", summary="Backfill job status (proxied)")
async def get_backfill(job_id: str) -> dict[str, Any]:
    code, body = await _forward("GET", f"{_urls.market_data}{_BACKFILL_BASE}/backfill/{job_id}")
    return _passthrough(code, body)


@router.post("/candles/backfill/{job_id}/cancel", summary="Cancel a backfill job (proxied)")
async def cancel_backfill(job_id: str) -> dict[str, Any]:
    code, body = await _forward("POST", f"{_urls.market_data}{_BACKFILL_BASE}/backfill/{job_id}/cancel")
    out = _passthrough(code, body)
    _publish_audit("candle_backfill_cancelled", actor="operator", payload={"job_id": job_id})
    return out


# ---------------------------------------------------------------------------
# Backtests (proxied to backtest-engine-svc)
# ---------------------------------------------------------------------------

_BACKTEST_BASE = "/api/v1/ops/backtest"


@router.get("/backtest/catalog", summary="Strategy catalog (proxied)")
async def backtest_catalog() -> dict[str, Any]:
    code, body = await _forward("GET", f"{_urls.backtest_engine}{_BACKTEST_BASE}/catalog")
    return _passthrough(code, body)


@router.post("/backtest", summary="Create backtest job(s) (proxied)", status_code=202)
async def create_backtest(body: dict[str, Any]) -> dict[str, Any]:
    code, result = await _forward("POST", f"{_urls.backtest_engine}{_BACKTEST_BASE}", json_body=body)
    out = _passthrough(code, result)
    _publish_audit(
        "backtest_requested",
        actor=str(body.get("requested_by", "operator")),
        payload={
            "strategy_ids": body.get("strategy_ids"),
            "symbol": body.get("symbol"),
            "interval": body.get("interval"),
            "is_research_override": bool(body.get("overrides")),
            "jobs": [j.get("job_id") for j in out.get("jobs", [])],
        },
    )
    return out


@router.get("/backtest/compare", summary="Compare backtest runs (proxied)")
async def compare_backtests(request: Request) -> dict[str, Any]:
    code, body = await _forward(
        "GET", f"{_urls.backtest_engine}{_BACKTEST_BASE}/compare", params=dict(request.query_params)
    )
    return _passthrough(code, body)


@router.get("/backtest/results", summary="Completed backtest runs with metrics (proxied)")
async def list_backtest_results(request: Request) -> dict[str, Any]:
    # Before /backtest/{job_id}, which would take "results" as an id and drop the query.
    code, body = await _forward(
        "GET", f"{_urls.backtest_engine}{_BACKTEST_BASE}/results", params=dict(request.query_params)
    )
    return _passthrough(code, body)


@router.get("/backtest", summary="List backtest jobs (proxied)")
async def list_backtests(request: Request) -> dict[str, Any]:
    code, body = await _forward("GET", f"{_urls.backtest_engine}{_BACKTEST_BASE}", params=dict(request.query_params))
    return _passthrough(code, body)


@router.get("/backtest/{job_id}", summary="Backtest job status (proxied)")
async def get_backtest(job_id: str) -> dict[str, Any]:
    code, body = await _forward("GET", f"{_urls.backtest_engine}{_BACKTEST_BASE}/{job_id}")
    return _passthrough(code, body)


@router.get("/backtest/{job_id}/result", summary="Backtest result (proxied)")
async def get_backtest_result(job_id: str) -> dict[str, Any]:
    code, body = await _forward("GET", f"{_urls.backtest_engine}{_BACKTEST_BASE}/{job_id}/result")
    return _passthrough(code, body)


@router.post("/backtest/{job_id}/cancel", summary="Cancel a backtest job (proxied)")
async def cancel_backtest(job_id: str) -> dict[str, Any]:
    code, body = await _forward("POST", f"{_urls.backtest_engine}{_BACKTEST_BASE}/{job_id}/cancel")
    out = _passthrough(code, body)
    _publish_audit("backtest_cancelled", actor="operator", payload={"job_id": job_id})
    return out
