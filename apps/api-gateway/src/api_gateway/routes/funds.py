"""TEFAS fund API proxy endpoints.

Read-only pass-through to market-data-svc's fund lane. This surface is entirely
off the capital path: no order, intent, risk check or venue call exists behind
any of it, and none should be added here.

Query parameters are forwarded explicitly rather than by splatting the request.
A gateway proxy that silently drops a field it did not think to declare has cost
this platform an analysis before, and a dropped ``kategori`` here would quietly
serve the whole universe where the page asked for one slice.

503 from downstream is passed through with its body intact: on a cold start it
means "the ingest cycle has not run yet", which is the reason the operator needs
to see rather than a generic failure.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
from fastapi import APIRouter, Body, HTTPException, Query, status
from pydantic import BaseModel, Field

from api_gateway.service_urls import ServiceURLs
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/funds", tags=["funds"])

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None

#: The radar carries every tradeable fund with its measures — about a thousand
#: rows. Generous, but it is one query against stored rows, not a computation.
_TIMEOUT = 20.0


def init_funds_routes(urls: ServiceURLs, http_client: httpx.AsyncClient) -> None:
    """Initialize fund route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


async def _forward(
    path: str,
    *,
    params: dict[str, Any] | None = None,
    method: str = "GET",
    json_body: dict[str, Any] | None = None,
) -> Any:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    url = f"{_urls.market_data}{path}"
    # A None parameter is dropped, not forwarded. httpx serialises None as an
    # EMPTY STRING, which FastAPI then binds as "" rather than None — and "not
    # filtered" becomes "filtered to the empty category", which matches nothing.
    # The radar returned its cold-start 503 on a fully populated database
    # because of this, and only through the gateway: calling the service
    # directly worked, because nothing was inserting the empty string.
    query = {k: v for k, v in (params or {}).items() if v is not None}
    try:
        response = await _http_client.request(method, url, params=query or None, json=json_body, timeout=_TIMEOUT)
    except httpx.TimeoutException as exc:
        logger.error("funds_downstream_timeout", url=url)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="fund data timed out") from exc
    except httpx.HTTPError as exc:
        logger.error("funds_downstream_unreachable", url=url, error=str(exc))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="market data service unreachable") from exc
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response.json()


@router.get("/coverage", summary="How much TEFAS history is stored")
async def coverage() -> Any:
    return await _forward("/api/v1/funds/coverage")


@router.get("/benchmarks", summary="Inflation, the deposit rate and the market indices")
async def benchmarks() -> Any:
    return await _forward("/api/v1/funds/benchmarks")


@router.get("/radar", summary="Every tradeable fund with what its own series measures")
async def radar(
    kategori: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=3000, ge=1, le=5000),
) -> Any:
    payload = await _forward("/api/v1/funds/radar", params={"kategori": kategori, "limit": limit})
    logger.info("funds_radar_proxied", count=payload.get("count"), kategori=kategori)
    return payload


@router.get("/day", summary="What the fund universe did on its last session")
async def day() -> Any:
    return await _forward("/api/v1/funds/day")


@router.get("/splits", summary="Unit splits, which make that day's flow unreadable")
async def splits() -> Any:
    return await _forward("/api/v1/funds/splits")


@router.get("/disclosures", summary="SPK bulletin decisions and newswire items about funds")
async def disclosures(
    kaynak: str | None = Query(default=None, max_length=16),
    limit: int = Query(default=100, ge=1, le=500),
) -> Any:
    return await _forward("/api/v1/funds/disclosures", params={"kaynak": kaynak, "limit": limit})


class HoldingCreateProxy(BaseModel):
    """Mirrors the downstream HoldingCreate field for field.

    A field missing here is silently dropped rather than rejected, so a typo
    would store a position with no purchase date and no cost.
    """

    fon_kodu: str = Field(min_length=1, max_length=16)
    adet: float = Field(gt=0)
    birim_maliyet: float = Field(gt=0)
    alim_tarihi: date
    not_metni: str | None = Field(default=None, max_length=500)


@router.get("/holdings", summary="Hand-entered positions, valued against cost and against cash")
async def list_holdings() -> Any:
    return await _forward("/api/v1/funds/holdings")


@router.post("/holdings", status_code=201, summary="Record a position")
async def create_holding(body: HoldingCreateProxy = Body(...)) -> Any:
    payload = body.model_dump(mode="json")
    logger.info("fund_holding_proxy_recorded", fon_kodu=payload["fon_kodu"])
    return await _forward("/api/v1/funds/holdings", method="POST", json_body=payload)


@router.delete("/holdings/{holding_id}", summary="Remove a recorded position")
async def remove_holding(holding_id: int) -> Any:
    return await _forward(f"/api/v1/funds/holdings/{holding_id}", method="DELETE")


@router.get("/models", summary="Ready-made mixes, built for a goal rather than ranked on past return")
async def list_models() -> Any:
    return await _forward("/api/v1/funds/models")


class CustomMixProxy(BaseModel):
    """Mirrors the downstream CustomMix field for field."""

    weights: dict[str, float] = Field(min_length=1)
    per_category: int = Field(default=3, ge=1, le=6)
    label: str = Field(default="custom", max_length=48)


@router.post("/models/custom", summary="Build a mix from supplied category weights")
async def build_custom(body: CustomMixProxy = Body(...)) -> Any:
    return await _forward("/api/v1/funds/models/custom", method="POST", json_body=body.model_dump(mode="json"))


@router.get("/models/{goal_key}", summary="One goal's mix, selected from the measured universe")
async def build_model(goal_key: str) -> Any:
    return await _forward(f"/api/v1/funds/models/{goal_key}")


@router.get("/forecasts", summary="Past AI forward calls and how they actually turned out")
async def forecasts(limit: int = Query(default=100, ge=1, le=500)) -> Any:
    return await _forward("/api/v1/funds/forecasts", params={"limit": limit})


@router.get("/{fon_kodu}", summary="One fund's path, its peers' path, and its flows")
async def fund_detail(
    fon_kodu: str,
    window: str = Query(default="1y", max_length=8),
) -> Any:
    """Declared LAST, after every fixed path including /holdings.

    A path parameter this broad catches anything, so a fixed route declared
    below it is unreachable: `/funds/holdings` would arrive here as a request
    for a fund whose code is "holdings", and the failure would be a 404 on a
    route that plainly exists.
    """
    return await _forward(f"/api/v1/funds/{fon_kodu}", params={"window": window})
