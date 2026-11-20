"""Unit tests for the FastAPI app skeleton (no lifespan / no infra)."""

from __future__ import annotations

from fastapi import FastAPI
from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.main import create_app, status_snapshot


def test_create_app_returns_fastapi_with_status_route():
    app = create_app(LLMResearchSettings())
    assert isinstance(app, FastAPI)
    paths = {getattr(r, "path", None) for r in app.routes}
    assert "/status" in paths
    # Hardening adds a /health route.
    assert "/health" in paths


def test_status_reports_shadow_only():
    """The /status snapshot must advertise shadow-only for operator clarity."""
    snap = status_snapshot(LLMResearchSettings())
    assert snap["service"] == "llm-research-svc"
    assert snap["shadow_only"] is True
    assert snap["status"] in {"ready", "starting"}
