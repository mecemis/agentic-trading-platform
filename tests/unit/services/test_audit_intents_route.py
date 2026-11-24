"""Contract tests for the audit-svc intent-history endpoint.

The immutable audit log is the only durable record of intent verdicts
(``signal.intent.approved`` / ``signal.intent.rejected`` events;
``trading.trade_intents`` was never wired up). This endpoint serves the
chart intent overlay with symbol/time-bounded queries.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from audit_svc import routes as audit_routes
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

T0 = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)


def _approved_event(created_at: datetime) -> SimpleNamespace:
    return SimpleNamespace(
        event_type="signal.intent.approved",
        environment="shadow",
        created_at=created_at,
        payload={
            "symbol": "BTC-USDT",
            "direction": "short",
            "intent_id": "intent-a1",
            "strategy_id": "example-tsmom-v1-mop-v1",
            "quantity": "0.00841553",
            "approved_at": "2026-07-01T12:00:00Z",
            "risk_checks_passed": ["kill_switch"],
        },
    )


def _rejected_event(created_at: datetime) -> SimpleNamespace:
    return SimpleNamespace(
        event_type="signal.intent.rejected",
        environment="shadow",
        created_at=created_at,
        payload={
            "symbol": "BTC-USDT",
            "direction": "long",
            "intent_id": "intent-r1",
            "strategy_id": "example-momentum-v1",
            "rejected_at": "2026-07-01T11:00:00Z",
            "rejection_reason": "Risk engine rejected: max_exposure",
            "risk_checks_failed": ["max_exposure"],
        },
    )


class _StubResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _StubResult:
        return self

    def all(self) -> list[Any]:
        return self._rows


class _StubSession:
    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows
        self.statements: list[str] = []

    async def execute(self, statement: Any, params: Any = None) -> _StubResult:
        try:
            # Literal binds so tests can inspect filter values in the SQL.
            self.statements.append(str(statement.compile(compile_kwargs={"literal_binds": True})))
        except Exception:  # noqa: BLE001 - non-compilable statements
            self.statements.append(str(statement))
        return _StubResult(self.rows)


@pytest.fixture()
def session() -> _StubSession:
    # DESC from the DB (most recent first); the route returns ascending.
    return _StubSession([_approved_event(T0), _rejected_event(T0 - timedelta(hours=1))])


@pytest.fixture()
def client(session: _StubSession, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    @asynccontextmanager
    async def _stub_get_session() -> AsyncIterator[_StubSession]:
        yield session

    monkeypatch.setattr(audit_routes, "get_session", _stub_get_session)
    app = FastAPI()
    app.include_router(audit_routes.router)
    return TestClient(app)


def test_intents_contract_and_ascending_order(client: TestClient) -> None:
    resp = client.get(
        "/api/v1/audit/intents",
        params={
            "symbol": "BTC-USDT",
            "environment": "shadow",
            "from": "2026-07-01T00:00:00Z",
            "to": "2026-07-02T00:00:00Z",
            "limit": 100,
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 2
    first, second = body["intents"]
    # Ascending by created_at: the rejected (older) event comes first.
    assert first["verdict"] == "rejected"
    assert datetime.fromisoformat(first["created_at"].replace("Z", "+00:00")) == T0 - timedelta(hours=1)
    assert first["direction"] == "long"
    assert first["strategy_id"] == "example-momentum-v1"
    assert first["reason"] == "Risk engine rejected: max_exposure"
    assert first["quantity"] is None
    assert first["intent_id"] == "intent-r1"

    assert second["verdict"] == "approved"
    assert second["quantity"] == "0.00841553"
    assert second["reason"] is None


def test_intents_symbol_filter_hits_payload_json(client: TestClient, session: _StubSession) -> None:
    resp = client.get("/api/v1/audit/intents", params={"symbol": "BTC-USDT"})

    assert resp.status_code == 200
    sql = session.statements[-1]
    assert "payload" in sql  # symbol filter reaches the JSONB column
    assert "created_at DESC" in sql


def test_intents_verdict_filter_narrows_event_types(client: TestClient, session: _StubSession) -> None:
    resp = client.get(
        "/api/v1/audit/intents",
        params={"symbol": "BTC-USDT", "verdict": "rejected"},
    )

    assert resp.status_code == 200
    sql = session.statements[-1]
    assert "signal.intent.rejected" in sql
    assert "signal.intent.approved" not in sql


def test_intents_requires_symbol(client: TestClient) -> None:
    assert client.get("/api/v1/audit/intents").status_code == 422


def test_intents_rejects_unknown_verdict(client: TestClient) -> None:
    resp = client.get(
        "/api/v1/audit/intents",
        params={"symbol": "BTC-USDT", "verdict": "maybe"},
    )
    assert resp.status_code == 422


def test_intents_rejects_oversized_limit(client: TestClient) -> None:
    resp = client.get(
        "/api/v1/audit/intents",
        params={"symbol": "BTC-USDT", "limit": 99999},
    )
    assert resp.status_code == 422
