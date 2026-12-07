"""API gateway ops (backfill) proxy contract tests.

The gateway forwards ``/api/v1/ops/candles/*`` to market-data-svc verbatim,
propagates downstream status codes/bodies, and maps transport failures to 502.
"""

from __future__ import annotations

import json

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.ops import init_ops_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

MARKET_DATA_URL = "http://market-data.test"
BACKTEST_URL = "http://backtest-engine.test"


class _Downstream:
    def __init__(self) -> None:
        self.last_request: httpx.Request | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.last_request = request
        path = request.url.path
        if path.endswith("/validate-symbol"):
            return httpx.Response(200, json={"symbol": "BTC-USDT", "valid": True, "reason": None})
        if path.endswith("/coverage"):
            if request.url.params.get("symbol") == "BOOM":
                raise httpx.ConnectError("connection refused", request=request)
            return httpx.Response(200, json={"expected_candles": 24, "symbol_valid": True})
        if path == "/api/v1/ops/candles/backfill" and request.method == "POST":
            body = json.loads(request.content or b"{}")
            if body.get("confirm") and not body.get("dry_run"):
                return httpx.Response(202, json={"dry_run": False, "created": True, "job": {"job_id": "job-1"}})
            return httpx.Response(202, json={"dry_run": True, "plan": {"expected_candles": 24}})
        if path == "/api/v1/ops/candles/backfill" and request.method == "GET":
            return httpx.Response(200, json={"jobs": []})
        if path == "/api/v1/ops/backtest/results":
            return httpx.Response(200, json={"runs": [{"job_id": "job-1"}]})
        if path.endswith("/cancel"):
            return httpx.Response(200, json={"job_id": "job-1", "status": "cancelled"})
        if "/backfill/" in path:
            return httpx.Response(404, json={"detail": "backfill job not found"})
        return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture()
def downstream() -> _Downstream:
    return _Downstream()


@pytest.fixture()
def client(downstream: _Downstream) -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(downstream.handler))
    init_ops_routes(ServiceURLs(market_data=MARKET_DATA_URL, backtest_engine=BACKTEST_URL), http_client)
    return TestClient(app)


def test_validate_symbol_proxied(client: TestClient, downstream: _Downstream) -> None:
    resp = client.get("/api/v1/ops/candles/validate-symbol", params={"symbol": "BTC-USDT"})
    assert resp.status_code == 200
    assert resp.json()["valid"] is True
    assert downstream.last_request is not None
    assert downstream.last_request.url.host == "market-data.test"


def test_coverage_proxied(client: TestClient) -> None:
    resp = client.get("/api/v1/ops/candles/coverage", params={"symbol": "BTC-USDT", "interval": "1h"})
    assert resp.status_code == 200
    assert resp.json()["expected_candles"] == 24


def test_dry_run_backfill_proxied(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/ops/candles/backfill",
        json={"symbol": "BTC-USDT", "interval": "1h", "mode": "missing_only", "confirm": False},
    )
    assert resp.status_code == 202
    assert resp.json()["dry_run"] is True


def test_confirm_backfill_proxied(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/ops/candles/backfill",
        json={"symbol": "BTC-USDT", "interval": "1h", "mode": "missing_only", "confirm": True},
    )
    assert resp.status_code == 202
    assert resp.json()["job"]["job_id"] == "job-1"


def test_list_jobs_proxied(client: TestClient) -> None:
    resp = client.get("/api/v1/ops/candles/backfill")
    assert resp.status_code == 200
    assert resp.json() == {"jobs": []}


def test_missing_job_404_propagates(client: TestClient) -> None:
    resp = client.get("/api/v1/ops/candles/backfill/nope")
    assert resp.status_code == 404


def test_cancel_proxied(client: TestClient) -> None:
    resp = client.post("/api/v1/ops/candles/backfill/job-1/cancel")
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"


def test_transport_failure_maps_to_502(client: TestClient) -> None:
    resp = client.get("/api/v1/ops/candles/coverage", params={"symbol": "BOOM", "interval": "1h"})
    assert resp.status_code == 502


def test_backtest_results_proxied_with_their_limit(client: TestClient, downstream: _Downstream) -> None:
    # Not swallowed by /backtest/{job_id}, which would drop the query string.
    resp = client.get("/api/v1/ops/backtest/results", params={"limit": 50})
    assert resp.status_code == 200
    assert resp.json()["runs"][0]["job_id"] == "job-1"
    assert downstream.last_request is not None
    assert downstream.last_request.url.host == "backtest-engine.test"
    assert downstream.last_request.url.params.get("limit") == "50"
