"""Route-level tests for the backtest command API (TestClient + fake service)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from backtest_engine_svc.jobs import ops_routes
from backtest_engine_svc.jobs.models import BacktestJob
from backtest_engine_svc.jobs.service import BacktestCapError, BacktestServiceError
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _job(status: str = "queued") -> BacktestJob:
    return BacktestJob(
        id="job-1",
        idempotency_key="k",
        strategy_id="example-tsmom-v1",
        strategy_family="tsmom",
        strategy_version="1.0.0",
        config_source="baseline",
        config_snapshot={"lookback_bars": 30},
        overrides=None,
        is_research_override=False,
        symbol="BTC-USDT",
        exchange="binance",
        market_type="perp",
        interval="1h",
        start_ts=datetime(2026, 1, 1, tzinfo=UTC),
        end_ts=datetime(2026, 2, 1, tzinfo=UTC),
        initial_capital=100_000.0,
        slippage_bps=5.0,
        fee_rate_bps=10.0,
        leverage=1.0,
        execution_model="fill_simulator",
        code_git_sha="abc123",
        engine_version="0.1.0",
        data_policy="available_only",
        status=status,
        progress_pct=0.0,
        error=None,
        requested_by="operator",
        result_id="res-1" if status == "completed" else None,
    )


class _FakeService:
    def __init__(self) -> None:
        self.jobs: dict[str, BacktestJob] = {}
        self.results: dict[str, dict[str, Any]] = {}
        self.raise_on_create: Exception | None = None
        self.catalog = [
            {"strategy_id": "example-tsmom-v1", "family": "tsmom", "status_label": "LIVE", "backtestable": True},
            {
                "strategy_id": "liq-btc-v1",
                "family": "breakout",
                "status_label": "KILLED",
                "backtestable": True,
                "why": "Killed: failed mainnet validation",
            },
        ]

    async def get_catalog(self) -> list[dict[str, Any]]:
        return self.catalog

    async def create(self, **_: Any) -> list[dict[str, Any]]:
        if self.raise_on_create is not None:
            raise self.raise_on_create
        job = _job()
        self.jobs[job.id] = job
        return [{"strategy_id": "example-tsmom-v1", "job_id": job.id, "status": "queued", "created": True}]

    async def get_job(self, job_id: str) -> BacktestJob | None:
        return self.jobs.get(job_id)

    async def list_jobs(self, **_: Any) -> list[BacktestJob]:
        return list(self.jobs.values())

    async def get_result(self, job_id: str) -> dict[str, Any] | None:
        return self.results.get(job_id)

    async def compare(self, job_ids: list[str]) -> dict[str, Any]:
        if len(job_ids) > 3:
            raise BacktestServiceError("compare is limited to 3 runs")
        return {"runs": [{"job_id": j} for j in job_ids]}

    async def cancel(self, job_id: str) -> bool:
        return job_id in self.jobs

    async def list_result_summaries(self, *, limit: int) -> list[dict[str, Any]]:
        self.summaries_limit = limit
        return [{"job_id": "job-1", "strategy_id": "example-tsmom-v1", "sharpe_ratio": 1.2}]


def _client(service: _FakeService) -> TestClient:
    app = FastAPI()
    app.include_router(ops_routes.router)
    ops_routes.init_backtest_ops_routes(service)  # type: ignore[arg-type]
    return TestClient(app)


def test_catalog_lists_killed_strategy() -> None:
    client = _client(_FakeService())
    resp = client.get("/api/v1/ops/backtest/catalog")
    assert resp.status_code == 200
    labels = {s["status_label"] for s in resp.json()["strategies"]}
    assert "KILLED" in labels and "LIVE" in labels


def test_create_returns_jobs() -> None:
    svc = _FakeService()
    client = _client(svc)
    resp = client.post(
        "/api/v1/ops/backtest",
        json={
            "strategy_ids": ["example-tsmom-v1"],
            "symbol": "BTC-USDT",
            "interval": "1h",
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-02-01T00:00:00Z",
        },
    )
    assert resp.status_code == 202
    assert resp.json()["jobs"][0]["job_id"] == "job-1"


def test_create_unknown_strategy_422() -> None:
    svc = _FakeService()
    svc.raise_on_create = BacktestServiceError("unknown strategy_id: nope")
    client = _client(svc)
    resp = client.post(
        "/api/v1/ops/backtest",
        json={
            "strategy_ids": ["nope"],
            "symbol": "BTC-USDT",
            "interval": "1h",
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-02-01T00:00:00Z",
        },
    )
    assert resp.status_code == 422


def test_create_cap_429() -> None:
    svc = _FakeService()
    svc.raise_on_create = BacktestCapError("would exceed max_concurrent_backtests (4)")
    client = _client(svc)
    resp = client.post(
        "/api/v1/ops/backtest",
        json={
            "strategy_ids": ["example-tsmom-v1"],
            "symbol": "BTC-USDT",
            "interval": "1h",
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-02-01T00:00:00Z",
        },
    )
    assert resp.status_code == 429


def test_get_job_404() -> None:
    client = _client(_FakeService())
    assert client.get("/api/v1/ops/backtest/nope").status_code == 404


def test_result_409_when_not_ready() -> None:
    svc = _FakeService()
    svc.jobs["job-1"] = _job(status="running")
    client = _client(svc)
    resp = client.get("/api/v1/ops/backtest/job-1/result")
    assert resp.status_code == 409


def test_result_returns_when_ready() -> None:
    svc = _FakeService()
    svc.jobs["job-1"] = _job(status="completed")
    svc.results["job-1"] = {"total_trades": 42, "net_pnl": 100.0, "trades": []}
    client = _client(svc)
    resp = client.get("/api/v1/ops/backtest/job-1/result")
    assert resp.status_code == 200
    assert resp.json()["result"]["total_trades"] == 42


def test_compare_max_three() -> None:
    client = _client(_FakeService())
    ok = client.get("/api/v1/ops/backtest/compare", params={"ids": "a,b,c"})
    assert ok.status_code == 200
    too_many = client.get("/api/v1/ops/backtest/compare", params={"ids": "a,b,c,d"})
    assert too_many.status_code == 422


def test_cancel_conflict_when_missing() -> None:
    client = _client(_FakeService())
    assert client.post("/api/v1/ops/backtest/nope/cancel").status_code == 409


def test_results_lists_completed_run_summaries() -> None:
    svc = _FakeService()
    client = _client(svc)
    resp = client.get("/api/v1/ops/backtest/results", params={"limit": 20})
    assert resp.status_code == 200
    assert resp.json()["runs"][0]["sharpe_ratio"] == 1.2
    assert svc.summaries_limit == 20


def test_results_limit_is_bounded() -> None:
    client = _client(_FakeService())
    assert client.get("/api/v1/ops/backtest/results", params={"limit": 0}).status_code == 422
    assert client.get("/api/v1/ops/backtest/results", params={"limit": 201}).status_code == 422


def test_a_job_shows_the_parameters_it_ran_with() -> None:
    """promotion-svc checks a run used the strategy's own parameters before it counts as evidence."""
    svc = _FakeService()
    svc.jobs["job-1"] = _job(status="completed")
    client = _client(svc)
    resp = client.get("/api/v1/ops/backtest/job-1")
    assert resp.json()["config_snapshot"] == {"lookback_bars": 30}
