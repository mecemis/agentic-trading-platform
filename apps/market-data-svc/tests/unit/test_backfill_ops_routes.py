"""Route-level tests for the backfill command API (TestClient + fake service)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from market_data_svc.backfill import ops_routes
from market_data_svc.backfill.exchange_info import SymbolInfo, SymbolValidation
from market_data_svc.backfill.models import BackfillJob
from market_data_svc.backfill.planning import BackfillPlanError, Gap, estimate_job_size
from market_data_svc.backfill.service import BackfillCapError, BackfillPlan

_NOW = datetime(2026, 7, 5, tzinfo=UTC)


def _plan(*, symbol_valid: bool = True, cap_violations: tuple[str, ...] = (), expected: int = 24) -> BackfillPlan:
    return BackfillPlan(
        exchange="binance",
        symbol="BTC-USDT",
        market_type="perp",
        requested_interval="4h",
        stored_interval="1h",
        mode="requested_range",
        start=datetime(2026, 1, 1, tzinfo=UTC),
        end=datetime(2026, 1, 2, tzinfo=UTC),
        expected_candles=expected,
        gaps=(Gap(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)),),
        estimate=estimate_job_size(expected),
        symbol_valid=symbol_valid,
        symbol_reason=None if symbol_valid else "not tradable",
        onboard_time=None,
        cap_violations=cap_violations,
        idempotency_key="key123",
    )


def _job(status: str = "queued") -> BackfillJob:
    return BackfillJob(
        id="job-1",
        idempotency_key="key123",
        exchange="binance",
        symbol="BTC-USDT",
        binance_symbol="BTCUSDT",
        interval="1h",
        requested_interval="4h",
        market_type="perp",
        mode="requested_range",
        requested_start=datetime(2026, 1, 1, tzinfo=UTC),
        requested_end=datetime(2026, 1, 2, tzinfo=UTC),
        status=status,
        progress_pct=0.0,
        cursor_open_time=None,
        expected_candles=24,
        candles_fetched=0,
        candles_inserted=0,
        candles_skipped=0,
        gaps_remaining=[],
    )


class _FakeExchangeInfo:
    async def validate_symbol(self, *, market_type: str, symbol: str, monotonic: float) -> SymbolValidation:
        info = SymbolInfo(symbol.upper(), symbol.replace("-", ""), market_type, "TRADING", True, None)
        return SymbolValidation(valid=True, reason=None, info=info)


class _FakeService:
    def __init__(self) -> None:
        self._exchange_info = _FakeExchangeInfo()
        self.plan = _plan()
        self.jobs: dict[str, BackfillJob] = {}
        self.raise_on_create: Exception | None = None

    async def build_plan(self, **_: Any) -> BackfillPlan:
        return self.plan

    async def create_job(self, plan: BackfillPlan, *, requested_by: str, correlation_id: str | None):
        if self.raise_on_create is not None:
            raise self.raise_on_create
        job = _job()
        self.jobs[job.id] = job
        return job, True

    async def get_job(self, job_id: str) -> BackfillJob | None:
        return self.jobs.get(job_id)

    async def list_jobs(self, *, status: str | None, limit: int) -> list[BackfillJob]:
        return list(self.jobs.values())

    async def cancel_job(self, job_id: str) -> bool:
        return job_id in self.jobs


def _client(service: _FakeService) -> TestClient:
    app = FastAPI()
    app.include_router(ops_routes.router)
    ops_routes.init_ops_routes(service)  # type: ignore[arg-type]
    return TestClient(app)


def test_dry_run_returns_plan_without_creating() -> None:
    svc = _FakeService()
    client = _client(svc)
    resp = client.post(
        "/api/v1/ops/candles/backfill",
        json={
            "symbol": "BTC-USDT",
            "interval": "4h",
            "mode": "requested_range",
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-01-02T00:00:00Z",
            "confirm": False,
        },
    )
    assert resp.status_code == 202
    body = resp.json()
    assert body["dry_run"] is True
    assert body["plan"]["expected_candles"] == 24
    assert body["plan"]["stored_interval"] == "1h"
    assert svc.jobs == {}  # nothing created


def test_confirm_creates_job() -> None:
    svc = _FakeService()
    client = _client(svc)
    resp = client.post(
        "/api/v1/ops/candles/backfill",
        json={
            "symbol": "BTC-USDT",
            "interval": "4h",
            "mode": "requested_range",
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-01-02T00:00:00Z",
            "confirm": True,
        },
    )
    assert resp.status_code == 202
    body = resp.json()
    assert body["dry_run"] is False
    assert body["job"]["job_id"] == "job-1"
    assert len(svc.jobs) == 1


def test_confirm_cap_violation_returns_429() -> None:
    svc = _FakeService()
    svc.raise_on_create = BackfillCapError("max concurrent jobs reached (3)")
    client = _client(svc)
    resp = client.post(
        "/api/v1/ops/candles/backfill",
        json={
            "symbol": "BTC-USDT",
            "interval": "4h",
            "mode": "requested_range",
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-01-02T00:00:00Z",
            "confirm": True,
        },
    )
    assert resp.status_code == 429


def test_confirm_invalid_symbol_returns_422() -> None:
    svc = _FakeService()
    svc.raise_on_create = BackfillPlanError("not tradable")
    client = _client(svc)
    resp = client.post(
        "/api/v1/ops/candles/backfill",
        json={
            "symbol": "NOPE-USDT",
            "interval": "4h",
            "mode": "requested_range",
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-01-02T00:00:00Z",
            "confirm": True,
        },
    )
    assert resp.status_code == 422


def test_get_job_404_when_missing() -> None:
    svc = _FakeService()
    client = _client(svc)
    assert client.get("/api/v1/ops/candles/backfill/nope").status_code == 404


def test_validate_symbol_endpoint() -> None:
    svc = _FakeService()
    client = _client(svc)
    resp = client.get("/api/v1/ops/candles/validate-symbol", params={"symbol": "BTC-USDT", "market_type": "perp"})
    assert resp.status_code == 200
    assert resp.json()["valid"] is True


def test_cancel_conflict_when_not_cancellable() -> None:
    svc = _FakeService()
    client = _client(svc)
    assert client.post("/api/v1/ops/candles/backfill/nope/cancel").status_code == 409


# --- Backfill off (the default): coverage still answers, writes are refused ---


def _client_backfill_off(service: _FakeService) -> TestClient:
    app = FastAPI()
    app.include_router(ops_routes.router)
    ops_routes.init_ops_routes(service, backfill_enabled=False)  # type: ignore[arg-type]
    return TestClient(app)


_COVERAGE = "/api/v1/ops/candles/coverage?symbol=BTC-USDT&interval=4h&from=2026-01-01T00:00:00Z&to=2026-01-02T00:00:00Z"
_CONFIRM = {
    "symbol": "BTC-USDT",
    "interval": "4h",
    "mode": "requested_range",
    "start": "2026-01-01T00:00:00Z",
    "end": "2026-01-02T00:00:00Z",
    "confirm": True,
}


def test_coverage_reports_whether_backfill_is_on() -> None:
    on = _client(_FakeService()).get(_COVERAGE).json()
    off = _client_backfill_off(_FakeService()).get(_COVERAGE).json()

    assert (on["backfill_enabled"], on["actionable"]) == (True, True)
    assert (off["backfill_enabled"], off["actionable"]) == (False, False)
    assert off["gaps"] == on["gaps"]


def test_a_confirmed_backfill_is_refused_while_backfill_is_off() -> None:
    svc = _FakeService()
    resp = _client_backfill_off(svc).post("/api/v1/ops/candles/backfill", json=_CONFIRM)

    assert resp.status_code == 409
    assert "MARKET_DATA_BACKFILL_ENABLED" in resp.json()["detail"]
    assert svc.jobs == {}


def test_a_dry_run_still_plans_while_backfill_is_off() -> None:
    resp = _client_backfill_off(_FakeService()).post(
        "/api/v1/ops/candles/backfill", json={**_CONFIRM, "confirm": False}
    )

    assert resp.status_code == 202
    assert resp.json()["dry_run"] is True


def test_the_backfill_off_message_says_to_restart_every_service() -> None:
    # The supervisor reads .env once at start, so restarting one service keeps
    # the old value; the message must name the restart that reloads it.
    assert "make stop-all && make run-all" in ops_routes.BACKFILL_OFF_DETAIL
    assert "restart market-data-svc" not in ops_routes.BACKFILL_OFF_DETAIL
