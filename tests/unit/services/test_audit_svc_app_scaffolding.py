"""App scaffolding test for audit-svc.

Verifies the platform-standard ``/health`` endpoint responds 200 and
identifies the service correctly. The hardening wrapper at
``audit_svc.main:create_app`` installs correlation middleware,
rate-limit, metrics, and the standard health endpoints via
``apply_standard_hardening``.
"""

from __future__ import annotations

import pytest
from audit_svc.main import create_app
from fastapi.testclient import TestClient


@pytest.mark.unit
def test_health_endpoint_returns_200() -> None:
    app = create_app()
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["service"] == "audit-svc"
