"""Tests for the paper-execution /orders time-range filters (additive).

The chart signal overlay queries orders by (symbol, created_at range);
this verifies the new ``from``/``to`` params reach the SQL where-clause
and that omitting them keeps the original behavior.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from paper_execution_svc import routes as paper_routes
from platform_security import JWTSettings

pytestmark = pytest.mark.unit


class _FakeResult:
    def __init__(self, *, count: int = 0, rows: list[Any] | None = None) -> None:
        self._count = count
        self._rows = rows or []

    def scalar_one(self) -> int:
        return self._count

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[Any]:
        return self._rows


class _FakeSession:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, statement: Any, params: Any = None) -> _FakeResult:
        self.statements.append(str(statement))
        return _FakeResult()


@pytest.fixture()
def session() -> _FakeSession:
    return _FakeSession()


@pytest.fixture()
def client(session: _FakeSession, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    @asynccontextmanager
    async def _stub_get_session() -> AsyncIterator[_FakeSession]:
        yield session

    monkeypatch.setattr(paper_routes, "get_session", _stub_get_session)
    app = FastAPI()
    app.include_router(paper_routes.build_router(jwt_settings=JWTSettings(), auth_required=False))
    return TestClient(app)


def test_orders_without_range_has_no_created_at_filter(client: TestClient, session: _FakeSession) -> None:
    resp = client.get("/api/v1/paper/orders", params={"symbol": "BTC-USDT"})

    assert resp.status_code == 200
    assert resp.json()["orders"] == []
    row_query = session.statements[-1]
    assert "created_at >=" not in row_query
    assert "created_at <" not in row_query


def test_orders_with_range_filters_created_at(client: TestClient, session: _FakeSession) -> None:
    resp = client.get(
        "/api/v1/paper/orders",
        params={
            "symbol": "BTC-USDT",
            "from": "2026-05-01T00:00:00Z",
            "to": "2026-05-08T00:00:00Z",
        },
    )

    assert resp.status_code == 200
    row_query = session.statements[-1]
    assert "created_at >=" in row_query
    assert "created_at <" in row_query
