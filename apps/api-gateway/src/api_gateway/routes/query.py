"""Query endpoints that aggregate data from multiple services.

These read-only endpoints combine data from multiple downstream services
into single responses optimized for the dashboard frontend.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from api_gateway.service_urls import ServiceURLs
from platform_config import get_clock
from platform_models.enums import TradingEnvironment
from platform_observability import get_logger

logger = get_logger(__name__)

router = APIRouter(tags=["query"])

# Liveness endpoints registered by platform-observability report "ok";
# "healthy" is tolerated for services that predate that helper.
_HEALTHY_STATUSES = frozenset({"ok", "healthy"})

_urls: ServiceURLs = ServiceURLs()
_http_client: httpx.AsyncClient | None = None


def init_query_routes(
    urls: ServiceURLs,
    http_client: httpx.AsyncClient,
) -> None:
    """Initialize query route dependencies. Called once at startup."""
    global _urls, _http_client  # noqa: PLW0603
    _urls = urls
    _http_client = http_client


def _get_client() -> httpx.AsyncClient:
    if _http_client is None:
        raise RuntimeError("HTTP client not initialized")
    return _http_client


async def _safe_get(url: str, *, timeout: float = 5.0) -> Any:
    """GET from a downstream service, returning an error dict on failure.

    The parsed JSON is passed through as-is: an object or, for list
    endpoints (positions, snapshots, strategies), an array.
    """
    client = _get_client()
    try:
        resp = await client.get(url, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        logger.warning("downstream_fetch_failed", url=url, error=str(exc))
        return {"error": str(exc), "url": url}


# ---------------------------------------------------------------------------
# Dashboard overview
# ---------------------------------------------------------------------------

# Portfolio snapshots behind the overview's equity curve.
_OVERVIEW_SNAPSHOT_LIMIT = 200


@router.get(
    "/api/v1/dashboard/overview",
    summary="Aggregated dashboard overview",
    description=(
        "Combines portfolio balance, open positions, risk state, approved "
        "strategies and recent portfolio snapshots into a single response for "
        "the dashboard overview page."
    ),
)
async def dashboard_overview(
    environment: str = Query(default="paper", description="Trading environment"),
) -> dict[str, Any]:
    """Aggregate data from multiple services for the dashboard overview."""
    clock = get_clock()

    # Fetch data from all relevant services in parallel
    portfolio_task = _safe_get(f"{_urls.portfolio_state}/api/v1/portfolio/balance?environment={environment}")
    positions_task = _safe_get(f"{_urls.portfolio_state}/api/v1/portfolio/positions?environment={environment}")
    risk_task = _safe_get(f"{_urls.risk_engine}/api/v1/risk/state?environment={environment}")
    strategies_task = _safe_get(f"{_urls.strategy_registry}/api/v1/strategies/approved")
    snapshots_task = _safe_get(
        f"{_urls.portfolio_state}/api/v1/portfolio/snapshots?environment={environment}&limit={_OVERVIEW_SNAPSHOT_LIMIT}"
    )

    portfolio, positions, risk_state, strategies, snapshots = await asyncio.gather(
        portfolio_task, positions_task, risk_task, strategies_task, snapshots_task
    )

    return {
        "timestamp": clock.now().isoformat(),
        "environment": environment,
        "portfolio": portfolio,
        "positions": positions,
        "risk_state": risk_state,
        "active_strategies": strategies,
        "snapshots": snapshots,
    }


# ---------------------------------------------------------------------------
# Dashboard portfolio
# ---------------------------------------------------------------------------

# Snapshots behind the portfolio page's equity and drawdown history.
_PORTFOLIO_SNAPSHOT_LIMIT = 500


@router.get(
    "/api/v1/dashboard/portfolio",
    summary="Aggregated portfolio view",
    description=(
        "Combines balance, analytics (exposure by asset and strategy, "
        "concentration), positions, capital allocation and recent snapshots "
        "from portfolio-state-svc for the dashboard portfolio page."
    ),
)
async def dashboard_portfolio(
    environment: TradingEnvironment = Query(default=TradingEnvironment.PAPER, description="Trading environment"),
) -> dict[str, Any]:
    """Aggregate portfolio-state reads; a failing part becomes an error slot."""
    base = f"{_urls.portfolio_state}/api/v1/portfolio"
    env = {"environment": environment.value}

    balance, analytics, positions, allocations, snapshots = await asyncio.gather(
        _safe_get(f"{base}/balance?{urlencode(env)}"),
        _safe_get(f"{base}/analytics?{urlencode(env)}"),
        _safe_get(f"{base}/positions?{urlencode(env)}"),
        _safe_get(f"{base}/allocation?{urlencode(env)}"),
        _safe_get(f"{base}/snapshots?{urlencode({**env, 'limit': _PORTFOLIO_SNAPSHOT_LIMIT})}"),
    )

    return {
        "timestamp": get_clock().now().isoformat(),
        "environment": environment.value,
        "balance": balance,
        "analytics": analytics,
        "positions": positions,
        "allocations": allocations,
        "snapshots": snapshots,
    }


# ---------------------------------------------------------------------------
# Paper monitor
# ---------------------------------------------------------------------------

# Most recent simulated orders shown by default; paper-execution caps at 500.
_PAPER_ORDER_LIMIT = 100
_PAPER_ORDER_LIMIT_MAX = 500


@router.get(
    "/api/v1/dashboard/paper",
    summary="Paper book: open positions and simulated orders",
    description=(
        "Combines the paper book's positions from portfolio-state-svc with the "
        "most recent simulated orders from paper-execution-svc for the Paper "
        "Monitor page. A failing part becomes an error slot."
    ),
)
async def dashboard_paper(
    limit: int = Query(default=_PAPER_ORDER_LIMIT, ge=1, le=_PAPER_ORDER_LIMIT_MAX, description="Orders to return"),
) -> dict[str, Any]:
    env = TradingEnvironment.PAPER.value
    positions, orders = await asyncio.gather(
        _safe_get(f"{_urls.portfolio_state}/api/v1/portfolio/positions?{urlencode({'environment': env})}"),
        _safe_get(f"{_urls.paper_execution}/api/v1/paper/orders?{urlencode({'limit': limit})}"),
    )
    return {
        "timestamp": get_clock().now().isoformat(),
        "environment": env,
        "positions": positions,
        "orders": orders,
    }


# ---------------------------------------------------------------------------
# Dashboard audit log
# ---------------------------------------------------------------------------

# Newest audit events shown on the Admin page; audit-svc caps a page at 500.
_AUDIT_LIMIT = 100
_AUDIT_LIMIT_MAX = 500


@router.get(
    "/api/v1/dashboard/audit",
    summary="Audit log page",
    description=(
        "The newest audit-svc events, optionally of one event type, for the "
        "Admin page's audit tab. An unreachable audit-svc becomes an error slot."
    ),
)
async def dashboard_audit(
    limit: int = Query(default=_AUDIT_LIMIT, ge=1, le=_AUDIT_LIMIT_MAX, description="Events to return"),
    offset: int = Query(default=0, ge=0, description="Events to skip"),
    event_type: str | None = Query(default=None, description="Only this event type"),
) -> dict[str, Any]:
    query: dict[str, Any] = {"limit": limit, "offset": offset}
    if event_type is not None:
        query["event_type"] = event_type
    events = await _safe_get(f"{_urls.audit}/api/v1/audit/events?{urlencode(query)}")
    return {"timestamp": get_clock().now().isoformat(), "events": events}


# ---------------------------------------------------------------------------
# Dashboard notifications
# ---------------------------------------------------------------------------

# Most recent notifications shown on the alerts page.
_NOTIFICATION_LIMIT = 200


@router.get(
    "/api/v1/dashboard/notifications",
    summary="Operator notifications",
    description=(
        "Relays notification-svc's feed (Alertmanager alerts and operator "
        "events such as kill switch, promotions and admin actions), newest "
        "first, for the dashboard alerts page."
    ),
)
async def dashboard_notifications() -> dict[str, Any]:
    """Read the notification feed; a failing read becomes an error slot."""
    notifications = await _safe_get(
        f"{_urls.notification}/api/v1/notifications?{urlencode({'limit': _NOTIFICATION_LIMIT})}"
    )
    return {"timestamp": get_clock().now().isoformat(), "notifications": notifications}


# ---------------------------------------------------------------------------
# Dashboard strategies
# ---------------------------------------------------------------------------

# The registry's page-size cap; the registry is small enough for one page.
_STRATEGY_REGISTRY_LIMIT = 200


@router.get(
    "/api/v1/dashboard/strategies",
    summary="Aggregated strategies view",
    description=(
        "Combines the strategy registry (every stage, active or not) with "
        "portfolio analytics (per-strategy PnL contribution) for the "
        "dashboard strategies page."
    ),
)
async def dashboard_strategies(
    environment: TradingEnvironment = Query(default=TradingEnvironment.PAPER, description="Trading environment"),
) -> dict[str, Any]:
    """Aggregate registry and portfolio reads; a failing part becomes an error slot."""
    env = {"environment": environment.value}

    strategies, analytics, gates_skipped = await asyncio.gather(
        _safe_get(f"{_urls.strategy_registry}/api/v1/strategies/?{urlencode({'limit': _STRATEGY_REGISTRY_LIMIT})}"),
        _safe_get(f"{_urls.portfolio_state}/api/v1/portfolio/analytics?{urlencode(env)}"),
        # Which strategies were started on paper without the gates: the page marks them.
        _safe_get(f"{_urls.promotion}/api/v1/promotion/strategies/skipped"),
    )

    return {
        "timestamp": get_clock().now().isoformat(),
        "environment": environment.value,
        "strategies": strategies,
        "analytics": analytics,
        "gates_skipped": gates_skipped,
    }


# ---------------------------------------------------------------------------
# Dashboard risk
# ---------------------------------------------------------------------------

# Recent risk decisions shown on the risk page.
_RISK_EVALUATION_LIMIT = 50
_RISK_EVALUATION_EVENT = "risk.evaluation.completed"


@router.get(
    "/api/v1/dashboard/risk",
    summary="Aggregated risk view",
    description=(
        "Combines the live risk state, the thresholds the gate applies now "
        "(risk-engine /limits) and recent risk decisions from the audit log "
        "for the dashboard risk page."
    ),
)
async def dashboard_risk(
    environment: TradingEnvironment = Query(default=TradingEnvironment.PAPER, description="Trading environment"),
) -> dict[str, Any]:
    """Aggregate risk-engine and audit reads; a failing part becomes an error slot."""
    env = {"environment": environment.value}
    evaluations_query = {**env, "event_type": _RISK_EVALUATION_EVENT, "limit": _RISK_EVALUATION_LIMIT}

    state, limits, evaluations = await asyncio.gather(
        _safe_get(f"{_urls.risk_engine}/api/v1/risk/state?{urlencode(env)}"),
        _safe_get(f"{_urls.risk_engine}/api/v1/risk/limits?{urlencode(env)}"),
        _safe_get(f"{_urls.audit}/api/v1/audit/events?{urlencode(evaluations_query)}"),
    )

    return {
        "timestamp": get_clock().now().isoformat(),
        "environment": environment.value,
        "state": state,
        "limits": limits,
        "evaluations": evaluations,
    }


# ---------------------------------------------------------------------------
# Signal chain
# ---------------------------------------------------------------------------


@router.get(
    "/api/v1/dashboard/signal-chain",
    summary="Recent signal chain events",
    description=(
        "Returns the last N intents with their full lifecycle: created -> sized -> approved/rejected -> filled."
    ),
)
async def signal_chain(
    environment: str = Query(default="paper", description="Trading environment"),
    limit: int = Query(default=20, ge=1, le=100, description="Number of recent signals"),
) -> dict[str, Any]:
    """Fetch recent signal chain events for the dashboard signal timeline.

    It used to carry an ``evaluation_context`` field that called
    ``/api/v1/evaluation/recent``, which evaluation-svc has never served — that
    service exposes ``check-gates`` and ``evaluate`` and nothing else. The call
    could not succeed, ``_safe_get`` turned the 404 into an error string by
    design, and no caller read the field. Removed rather than backfilled: an
    endpoint built for a consumer that does not exist is a guess at what that
    consumer would want, and the right time to design it is when something
    actually needs recent evaluations.
    """
    clock = get_clock()

    # Fetch recent orders which represent the end of the signal chain
    orders = await _safe_get(f"{_urls.paper_execution}/api/v1/paper/orders?environment={environment}&limit={limit}")

    return {
        "timestamp": clock.now().isoformat(),
        "environment": environment,
        "limit": limit,
        "recent_orders": orders,
    }


# ---------------------------------------------------------------------------
# Market data (candlestick charts)
# ---------------------------------------------------------------------------


async def _proxy_market_data(path: str, params: dict[str, Any]) -> JSONResponse:
    """Proxy a read to market-data-svc, propagating its status and body.

    Unlike ``_safe_get`` (which folds failures into a 200 payload for the
    aggregate views), chart requests need real status codes so the frontend
    can distinguish validation errors from outages.
    """
    url = f"{_urls.market_data}{path}"
    client = _get_client()
    try:
        resp = await client.get(url, params=params, timeout=10.0)
    except httpx.HTTPError as exc:
        logger.warning("market_data_proxy_failed", url=url, error=str(exc))
        return JSONResponse(
            status_code=502,
            content={"detail": f"market-data-svc unavailable: {exc}"},
        )
    try:
        content = resp.json()
    except ValueError:
        content = {"detail": resp.text}
    return JSONResponse(status_code=resp.status_code, content=content)


@router.get(
    "/api/v1/market/candles",
    summary="OHLCV candles for charting (proxied to market-data-svc)",
    description=(
        "Bounded, cursor-paginated candle pages for the dashboard charts. "
        "Parameters and response contract are defined by market-data-svc "
        "GET /api/v1/candles."
    ),
)
async def market_candles(
    symbol: str = Query(description="Platform symbol, e.g. BTC-USDT"),
    exchange: str = Query(default="binance"),
    interval: str = Query(default="5m"),
    from_time: str | None = Query(default=None, alias="from"),
    to_time: str | None = Query(default=None, alias="to"),
    limit: int | None = Query(default=None),
) -> JSONResponse:
    # Values are passed through verbatim; market-data-svc owns validation.
    params: dict[str, Any] = {"symbol": symbol, "exchange": exchange, "interval": interval}
    if from_time is not None:
        params["from"] = from_time
    if to_time is not None:
        params["to"] = to_time
    if limit is not None:
        params["limit"] = limit
    return await _proxy_market_data("/api/v1/candles", params)


@router.get(
    "/api/v1/market/meta",
    summary="Stored candle coverage (proxied to market-data-svc)",
)
async def market_meta() -> JSONResponse:
    return await _proxy_market_data("/api/v1/candles/meta", {})


@router.get(
    "/api/v1/market/overview",
    summary="Market Pulse overview: Fear & Greed, funding, breadth, movers, BTC (proxied)",
)
async def market_overview() -> JSONResponse:
    return await _proxy_market_data("/api/v1/overview", {})


@router.get(
    "/api/v1/market/levels",
    summary="Support/resistance levels, zones, pivots and bias (proxied to market-data-svc)",
    description=(
        "Chart overlay levels computed on request from stored candles. "
        "Parameters and response contract are defined by market-data-svc "
        "GET /api/v1/levels."
    ),
)
async def market_levels(
    symbol: str = Query(description="Platform symbol, e.g. BTC-USDT"),
    exchange: str = Query(default="binance"),
    interval: str = Query(default="1h"),
    lookback: int | None = Query(default=None),
) -> JSONResponse:
    # Values are passed through verbatim; market-data-svc owns validation.
    params: dict[str, Any] = {"symbol": symbol, "exchange": exchange, "interval": interval}
    if lookback is not None:
        params["lookback"] = lookback
    return await _proxy_market_data("/api/v1/levels", params)


@router.get(
    "/api/v1/market/squeeze",
    summary="Ranked short-squeeze / long-flush candidates (proxied to market-data-svc)",
    description=(
        "Observation-only scanner ranking the tracked perp universe by squeeze "
        "evidence. Reads persisted hourly snapshots. Parameters and response "
        "contract are defined by market-data-svc GET /api/v1/squeeze. "
        "NOT a trading signal."
    ),
)
async def market_squeeze(
    direction: str = Query(default="short", description="short (squeeze) or long (flush)"),
    exchange: str = Query(default="binance"),
    limit: int | None = Query(default=None),
) -> JSONResponse:
    # Values are passed through verbatim; market-data-svc owns validation.
    params: dict[str, Any] = {"direction": direction, "exchange": exchange}
    if limit is not None:
        params["limit"] = limit
    return await _proxy_market_data("/api/v1/squeeze", params)


@router.get(
    "/api/v1/market/squeeze/{symbol}",
    summary="Decomposed squeeze evidence for one symbol (proxied to market-data-svc)",
    description=(
        "Per-symbol evidence vector, modelled liquidation ladder and (when a "
        "calibrated model is deployed) probability with its base rate. "
        "Contract defined by market-data-svc GET /api/v1/squeeze/{symbol}."
    ),
)
async def market_squeeze_detail(
    symbol: str,
    direction: str = Query(default="short", description="short (squeeze) or long (flush)"),
    exchange: str = Query(default="binance"),
) -> JSONResponse:
    params: dict[str, Any] = {"direction": direction, "exchange": exchange}
    return await _proxy_market_data(f"/api/v1/squeeze/{symbol}", params)


# ---------------------------------------------------------------------------
# Strategy signal overlays (executed orders → chart markers)
# ---------------------------------------------------------------------------

_SIGNAL_ENVIRONMENTS = {"paper"}
#: paper-execution-svc caps its /orders limit at 500 per page.
_PAPER_ORDERS_MAX_LIMIT = 500


def _epoch_seconds(value: str) -> int:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp())


def _optional_float(value: Any) -> float | None:
    return float(value) if value is not None else None


def _normalize_signal(order: dict[str, Any], *, time_field: str) -> dict[str, Any]:
    """Map one execution-service order row to the chart signal shape."""
    filled = _optional_float(order.get("filled_quantity")) or 0.0
    status = str(order.get("status", ""))
    return {
        "t": _epoch_seconds(order[time_field]),
        "side": order["side"],
        # paper-execution spells it "canceled"; normalize to one contract
        "status": "cancelled" if status == "canceled" else status,
        "price": _optional_float(order.get("avg_fill_price")) or _optional_float(order.get("price")),
        "quantity": filled if filled > 0 else (_optional_float(order.get("quantity")) or 0.0),
        "strategy_id": order.get("strategy_id", ""),
        "order_id": order["order_id"],
    }


@router.get(
    "/api/v1/market/signals",
    summary="Executed strategy orders for chart overlays",
    description=(
        "Paper orders placed by the platform for one symbol, normalized into "
        "chart-marker form (ascending "
        "epoch-second `t`). Read-only; sourced from the execution services' "
        "local order tables."
    ),
)
async def market_signals(
    symbol: str = Query(description="Platform symbol, e.g. BTC-USDT"),
    environment: str = Query(default="paper", description="paper"),
    from_time: str | None = Query(default=None, alias="from"),
    to_time: str | None = Query(default=None, alias="to"),
    limit: int = Query(default=500, ge=1, le=2000),
) -> JSONResponse:
    if environment not in _SIGNAL_ENVIRONMENTS:
        raise HTTPException(status_code=422, detail=f"environment must be one of: {sorted(_SIGNAL_ENVIRONMENTS)}")

    params: dict[str, Any] = {"symbol": symbol}
    if from_time is not None:
        params["from"] = from_time
    if to_time is not None:
        params["to"] = to_time

    url = f"{_urls.paper_execution}/api/v1/paper/orders"
    params["limit"] = min(limit, _PAPER_ORDERS_MAX_LIMIT)
    time_field = "created_at"

    client = _get_client()
    try:
        resp = await client.get(url, params=params, timeout=10.0)
    except httpx.HTTPError as exc:
        logger.warning("signals_proxy_failed", url=url, error=str(exc))
        return JSONResponse(status_code=502, content={"detail": f"execution service unavailable: {exc}"})

    if resp.status_code != 200:
        try:
            content = resp.json()
        except ValueError:
            content = {"detail": resp.text}
        return JSONResponse(status_code=resp.status_code, content=content)

    orders = resp.json().get("orders", [])
    signals = sorted(
        (_normalize_signal(order, time_field=time_field) for order in orders),
        key=lambda s: s["t"],
    )
    return JSONResponse(
        content={
            "environment": environment,
            "symbol": symbol,
            "from": from_time,
            "to": to_time,
            "count": len(signals),
            "signals": signals,
        }
    )


# ---------------------------------------------------------------------------
# Intent overlays (risk verdicts from the audit log → chart markers)
# ---------------------------------------------------------------------------


@router.get(
    "/api/v1/market/intents",
    summary="Intent verdicts for chart overlays",
    description=(
        "signal.intent.approved / signal.intent.rejected verdicts for one "
        "symbol, normalized from the audit log into chart-marker form "
        "(ascending epoch-second `t`). Rejected intents are the ones the "
        "risk gate blocked — trades that never reached the exchange."
    ),
)
async def market_intents(
    symbol: str = Query(description="Platform symbol, e.g. BTC-USDT"),
    environment: str = Query(default="paper", description="paper"),
    verdict: str | None = Query(default=None, description="approved or rejected (default both)"),
    from_time: str | None = Query(default=None, alias="from"),
    to_time: str | None = Query(default=None, alias="to"),
    limit: int = Query(default=500, ge=1, le=2000),
) -> JSONResponse:
    if environment not in _SIGNAL_ENVIRONMENTS:
        raise HTTPException(status_code=422, detail=f"environment must be one of: {sorted(_SIGNAL_ENVIRONMENTS)}")

    params: dict[str, Any] = {"symbol": symbol, "environment": environment, "limit": limit}
    if verdict is not None:
        params["verdict"] = verdict
    if from_time is not None:
        params["from"] = from_time
    if to_time is not None:
        params["to"] = to_time

    url = f"{_urls.audit}/api/v1/audit/intents"
    client = _get_client()
    try:
        resp = await client.get(url, params=params, timeout=10.0)
    except httpx.HTTPError as exc:
        logger.warning("intents_proxy_failed", url=url, error=str(exc))
        return JSONResponse(status_code=502, content={"detail": f"audit-svc unavailable: {exc}"})

    if resp.status_code != 200:
        try:
            content = resp.json()
        except ValueError:
            content = {"detail": resp.text}
        return JSONResponse(status_code=resp.status_code, content=content)

    intents = [
        {
            "t": _epoch_seconds(row["created_at"]),
            "verdict": row["verdict"],
            "direction": row.get("direction"),
            "strategy_id": row.get("strategy_id") or "",
            "quantity": _optional_float(row.get("quantity")),
            "reason": row.get("reason"),
            "intent_id": row.get("intent_id"),
        }
        for row in resp.json().get("intents", [])
    ]
    return JSONResponse(
        content={
            "environment": environment,
            "symbol": symbol,
            "count": len(intents),
            "intents": intents,
        }
    )


# ---------------------------------------------------------------------------
# Position overlays (open positions → chart entry-price lines)
# ---------------------------------------------------------------------------


@router.get(
    "/api/v1/market/positions",
    summary="Open positions for chart overlays",
    description=(
        "Currently open positions for one symbol (per strategy), normalized "
        "from portfolio-state for chart entry-price lines. Flat rows are "
        "filtered out; `opened_at` is epoch seconds UTC."
    ),
)
async def market_positions(
    symbol: str = Query(description="Platform symbol, e.g. BTC-USDT"),
    environment: str = Query(default="paper", description="paper"),
) -> JSONResponse:
    if environment not in _SIGNAL_ENVIRONMENTS:
        raise HTTPException(status_code=422, detail=f"environment must be one of: {sorted(_SIGNAL_ENVIRONMENTS)}")

    url = f"{_urls.portfolio_state}/api/v1/portfolio/positions"
    client = _get_client()
    try:
        resp = await client.get(url, params={"environment": environment, "symbol": symbol}, timeout=10.0)
    except httpx.HTTPError as exc:
        logger.warning("positions_proxy_failed", url=url, error=str(exc))
        return JSONResponse(status_code=502, content={"detail": f"portfolio-state unavailable: {exc}"})

    if resp.status_code != 200:
        try:
            content = resp.json()
        except ValueError:
            content = {"detail": resp.text}
        return JSONResponse(status_code=resp.status_code, content=content)

    positions = [
        {
            "strategy_id": row.get("strategy_id", ""),
            "side": row["side"],
            "quantity": float(row.get("quantity") or 0.0),
            "avg_entry_price": float(row.get("avg_entry_price") or 0.0),
            "current_price": float(row.get("current_price") or 0.0),
            "unrealized_pnl": float(row.get("unrealized_pnl") or 0.0),
            "opened_at": _epoch_seconds(row["opened_at"]) if row.get("opened_at") else None,
        }
        for row in resp.json()
        if row.get("side") in ("long", "short") and float(row.get("quantity") or 0.0) > 0
    ]
    return JSONResponse(
        content={
            "environment": environment,
            "symbol": symbol,
            "count": len(positions),
            "positions": positions,
        }
    )


# ---------------------------------------------------------------------------
# System health
# ---------------------------------------------------------------------------


@router.get(
    "/api/v1/system/health",
    summary="Health of all services",
    description="Pings each service /health endpoint and returns aggregated status.",
)
async def system_health() -> dict[str, Any]:
    """Check the health of all platform services."""
    clock = get_clock()

    # Every downstream the gateway knows; a test pins ServiceURLs to the runner.
    services = {name: getattr(_urls, name) for name in ServiceURLs.model_fields}

    async def _ping(name: str, base_url: str) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            client = _get_client()
            resp = await client.get(f"{base_url}/health", timeout=3.0)
            resp.raise_for_status()
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            data = resp.json()
            return {
                "service": name,
                "status": data.get("status", "ok"),
                "timestamp": data.get("timestamp"),
                "version": data.get("version"),
                "started_at": data.get("started_at"),
                "latency_ms": latency_ms,
            }
        except Exception as exc:
            return {
                "service": name,
                "status": "unhealthy",
                "error": str(exc),
                "latency_ms": None,
            }

    tasks = [_ping(name, url) for name, url in services.items()]
    results = await asyncio.gather(*tasks)

    service_map = {r["service"]: r for r in results}
    healthy_count = sum(1 for r in results if r["status"] in _HEALTHY_STATUSES)
    total_count = len(results)

    overall = "healthy" if healthy_count == total_count else "degraded"
    if healthy_count == 0:
        overall = "unhealthy"

    return {
        "status": overall,
        "timestamp": clock.now().isoformat(),
        "healthy_count": healthy_count,
        "total_count": total_count,
        "services": service_map,
    }
