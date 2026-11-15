"""Shared pytest fixtures for the crypto trading platform."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from platform_config.clock import SimulationClock, set_clock


@pytest.fixture()
def simulation_clock() -> SimulationClock:
    """Provide a SimulationClock fixed at 2026-01-01 00:00 UTC and install it globally."""
    clock = SimulationClock(
        start_time=datetime(2026, 1, 1, tzinfo=UTC),
    )
    set_clock(clock)
    return clock


@pytest.fixture()
def mock_nats() -> AsyncMock:
    """Provide a mock NATS JetStream client.

    The mock supports:
      - ``publish(subject, data)``
      - ``subscribe(subject, cb)``
      - ``pull_subscribe(subject, durable)``
    """
    js = AsyncMock()
    js.publish = AsyncMock(return_value=MagicMock(seq=1))
    js.subscribe = AsyncMock()
    js.pull_subscribe = AsyncMock()
    return js


@pytest.fixture()
def mock_redis() -> AsyncMock:
    """Provide a mock async Redis client.

    The mock supports basic get/set/delete/exists/expire operations.
    """
    redis: AsyncMock = AsyncMock()
    _store: dict[str, Any] = {}

    async def _get(key: str) -> Any:
        return _store.get(key)

    async def _set(key: str, value: Any, **kwargs: Any) -> bool:
        _store[key] = value
        return True

    async def _delete(*keys: str) -> int:
        count = 0
        for k in keys:
            if k in _store:
                del _store[k]
                count += 1
        return count

    async def _exists(*keys: str) -> int:
        return sum(1 for k in keys if k in _store)

    redis.get = AsyncMock(side_effect=_get)
    redis.set = AsyncMock(side_effect=_set)
    redis.delete = AsyncMock(side_effect=_delete)
    redis.exists = AsyncMock(side_effect=_exists)
    return redis
