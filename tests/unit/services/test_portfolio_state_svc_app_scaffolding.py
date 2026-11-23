"""App scaffolding test for portfolio-state-svc."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from portfolio_state_svc.main import create_app


@pytest.mark.unit
def test_health_endpoint_returns_200() -> None:
    app = create_app()
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["service"] == "portfolio-state-svc"
