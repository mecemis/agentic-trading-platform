"""Chart-bot API proxy endpoints.

Thin pass-through to chart-bot-svc (bot lifecycle + dry-run previews —
operator tooling; the Phase 3 executor path stays behind operator
activation and the risk engine). The dashboard's BotPanel calls these.

Bodies are forwarded verbatim: the downstream service re-validates every
plan against current candles, so the gateway adds no schema of its own
beyond passing dicts through — there is deliberately nothing here that
could drift from the downstream contract.
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi import status as http_status

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/chart-bots", tags=["chart-bots"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None

_QUICK_TIMEOUT = 10.0
#: Preview replays up to ~40k candles; generous but bounded.
_PREVIEW_TIMEOUT = 60.0


def init_chart_bot_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize chart-bot route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


async def _forward(
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    timeout: float,
) -> Any:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.chart_bot}{path}"
    try:
        response = await _http_client.request(method, url, json=json_body, params=params, timeout=timeout)
    except httpx.TimeoutException as exc:
        logger.error("chart_bot_downstream_timeout", url=url)
        raise HTTPException(
            status_code=http_status.HTTP_504_GATEWAY_TIMEOUT, detail="chart-bot request timed out"
        ) from exc
    except httpx.HTTPError as exc:
        logger.error("chart_bot_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(
            status_code=http_status.HTTP_502_BAD_GATEWAY, detail="chart-bot service unreachable"
        ) from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


@router.post("", summary="Create a draft bot from an accepted plan proposal")
async def create_bot(request: Request) -> Any:
    body = await request.json()
    logger.info("chart_bot_create_proxy_requested", symbol=body.get("symbol"), template=body.get("template"))
    return await _forward("POST", "/api/v1/chart-bots", json_body=body, timeout=_QUICK_TIMEOUT)


@router.get("", summary="List bots")
async def list_bots(symbol: str | None = None, status: str | None = None) -> Any:
    params: dict[str, Any] = {}
    if symbol is not None:
        params["symbol"] = symbol
    if status is not None:
        params["status"] = status
    return await _forward("GET", "/api/v1/chart-bots", params=params, timeout=_QUICK_TIMEOUT)


@router.get("/{bot_id}", summary="One bot with plan, tranches and events")
async def get_bot(bot_id: str) -> Any:
    return await _forward("GET", f"/api/v1/chart-bots/{bot_id}", timeout=_QUICK_TIMEOUT)


@router.post("/{bot_id}/archive", summary="Archive a non-running bot")
async def archive_bot(bot_id: str) -> Any:
    logger.info("chart_bot_archive_proxy_requested", bot_id=bot_id)
    return await _forward("POST", f"/api/v1/chart-bots/{bot_id}/archive", timeout=_QUICK_TIMEOUT)


@router.post("/{bot_id}/activate", summary="Activate a draft bot")
async def activate_bot(bot_id: str) -> Any:
    logger.info("chart_bot_activate_proxy_requested", bot_id=bot_id)
    return await _forward("POST", f"/api/v1/chart-bots/{bot_id}/activate", timeout=_QUICK_TIMEOUT)


@router.post("/{bot_id}/pause", summary="Pause an active bot")
async def pause_bot(bot_id: str) -> Any:
    logger.info("chart_bot_pause_proxy_requested", bot_id=bot_id)
    return await _forward("POST", f"/api/v1/chart-bots/{bot_id}/pause", timeout=_QUICK_TIMEOUT)


@router.post("/{bot_id}/resume", summary="Resume a paused bot")
async def resume_bot(bot_id: str) -> Any:
    logger.info("chart_bot_resume_proxy_requested", bot_id=bot_id)
    return await _forward("POST", f"/api/v1/chart-bots/{bot_id}/resume", timeout=_QUICK_TIMEOUT)


@router.post("/{bot_id}/stop", summary="Stop a bot (flattens its paper position)")
async def stop_bot(bot_id: str) -> Any:
    logger.info("chart_bot_stop_proxy_requested", bot_id=bot_id)
    return await _forward("POST", f"/api/v1/chart-bots/{bot_id}/stop", timeout=_QUICK_TIMEOUT)


@router.post("/{bot_id}/adaptation-mode", summary="Switch adaptation governance (autonomous/approval)")
async def set_adaptation_mode(bot_id: str, request: Request) -> Any:
    body = await request.json()
    logger.info("chart_bot_mode_proxy_requested", bot_id=bot_id, mode=body.get("mode"))
    return await _forward(
        "POST", f"/api/v1/chart-bots/{bot_id}/adaptation-mode", json_body=body, timeout=_QUICK_TIMEOUT
    )


@router.post("/{bot_id}/adaptation/approve", summary="Approve the parked adaptation proposal")
async def approve_adaptation(bot_id: str) -> Any:
    logger.info("chart_bot_adaptation_approve_proxy_requested", bot_id=bot_id)
    return await _forward("POST", f"/api/v1/chart-bots/{bot_id}/adaptation/approve", timeout=_QUICK_TIMEOUT)


@router.post("/{bot_id}/adaptation/reject", summary="Reject the parked adaptation proposal")
async def reject_adaptation(bot_id: str) -> Any:
    logger.info("chart_bot_adaptation_reject_proxy_requested", bot_id=bot_id)
    return await _forward("POST", f"/api/v1/chart-bots/{bot_id}/adaptation/reject", timeout=_QUICK_TIMEOUT)


@router.post("/preview", summary="Dry-run a plan against stored candles")
async def preview(request: Request) -> Any:
    body = await request.json()
    logger.info("chart_bot_preview_proxy_requested", symbol=body.get("symbol"))
    return await _forward("POST", "/api/v1/chart-bots/preview", json_body=body, timeout=_PREVIEW_TIMEOUT)
