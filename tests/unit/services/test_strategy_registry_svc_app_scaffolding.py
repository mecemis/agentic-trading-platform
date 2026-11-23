"""App scaffolding test for strategy-registry-svc."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from strategy_registry_svc.main import create_app


@pytest.mark.unit
def test_health_endpoint_returns_200() -> None:
    app = create_app()
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["service"] == "strategy-registry-svc"
