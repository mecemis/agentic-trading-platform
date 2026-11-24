"""Integration test fixtures.

These fixtures require running infrastructure (docker-compose up).
Use `pytest -m integration` to run these separately.
"""

from __future__ import annotations

import os

import pytest


@pytest.fixture()
def database_url() -> str:
    """PostgreSQL connection string from environment."""
    return os.environ.get("DATABASE_URL") or os.environ.get(
        "PLATFORM_DATABASE_URL",
        "postgresql+asyncpg://platform:platform@localhost:5432/platform",
    )


@pytest.fixture()
def nats_url() -> str:
    """NATS connection string from environment."""
    return os.environ.get("NATS_URL", "nats://localhost:4222")


@pytest.fixture()
def redis_url() -> str:
    """Redis connection string from environment."""
    return os.environ.get("REDIS_URL", "redis://localhost:6379/0")
