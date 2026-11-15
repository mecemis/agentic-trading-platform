"""Minimal async circuit breaker.

Three states:
  - CLOSED: calls flow through. Consecutive failures increment a counter;
    hitting ``failure_threshold`` transitions to OPEN.
  - OPEN: calls fail fast with ``CircuitBreakerOpen``. After
    ``reset_timeout`` the breaker moves to HALF_OPEN.
  - HALF_OPEN: a single probe call is allowed. Success closes the breaker;
    failure returns it to OPEN for another ``reset_timeout`` window.

The breaker is instance-scoped — each remote dependency should have
its own breaker. Do NOT share one breaker across unrelated services.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TypeVar

from platform_config import get_clock

T = TypeVar("T")


class CircuitState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreakerOpen(Exception):
    """Raised when the breaker is OPEN and a call is rejected."""


@dataclass
class CircuitBreaker:
    """Async-safe circuit breaker."""

    name: str
    failure_threshold: int = 5
    reset_timeout: float = 30.0
    half_open_max_probes: int = 1

    _state: CircuitState = field(default=CircuitState.CLOSED, init=False)
    _failure_count: int = field(default=0, init=False)
    _opened_at: float = field(default=0.0, init=False)
    _half_open_inflight: int = field(default=0, init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

    @property
    def state(self) -> CircuitState:
        return self._state

    async def call(self, operation: Callable[[], Awaitable[T]]) -> T:
        await self._before_call()
        try:
            result = await operation()
        except Exception:
            await self._on_failure()
            raise
        else:
            await self._on_success()
            return result

    async def _before_call(self) -> None:
        async with self._lock:
            now = get_clock().now().timestamp()
            if self._state is CircuitState.OPEN:
                if now - self._opened_at >= self.reset_timeout:
                    self._state = CircuitState.HALF_OPEN
                    self._half_open_inflight = 0
                else:
                    raise CircuitBreakerOpen(f"Circuit {self.name!r} is OPEN")
            if self._state is CircuitState.HALF_OPEN:
                if self._half_open_inflight >= self.half_open_max_probes:
                    raise CircuitBreakerOpen(f"Circuit {self.name!r} is HALF_OPEN and probing")
                self._half_open_inflight += 1

    async def _on_success(self) -> None:
        async with self._lock:
            if self._state is CircuitState.HALF_OPEN:
                self._half_open_inflight = max(0, self._half_open_inflight - 1)
            self._failure_count = 0
            self._state = CircuitState.CLOSED

    async def _on_failure(self) -> None:
        async with self._lock:
            if self._state is CircuitState.HALF_OPEN:
                self._half_open_inflight = max(0, self._half_open_inflight - 1)
                self._state = CircuitState.OPEN
                self._opened_at = get_clock().now().timestamp()
                return
            self._failure_count += 1
            if self._failure_count >= self.failure_threshold:
                self._state = CircuitState.OPEN
                self._opened_at = get_clock().now().timestamp()
