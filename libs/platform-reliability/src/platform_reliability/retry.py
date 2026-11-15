"""Retry with exponential backoff and jitter.

The default policy targets idempotent HTTP calls — short, bounded,
fail-closed. Callers that need different semantics should build their
own ``RetryPolicy``; the function signature is explicit.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class RetryPolicy:
    """Configuration for ``retry_async``."""

    max_attempts: int = 3
    initial_delay: float = 0.1
    max_delay: float = 2.0
    backoff_factor: float = 2.0
    jitter: float = 0.1
    retry_on: tuple[type[BaseException], ...] = (Exception,)

    def delay_for(self, attempt: int) -> float:
        """Compute the delay before ``attempt`` (1-indexed).

        ``attempt=1`` returns zero — the first call never waits.
        """
        if attempt <= 1:
            return 0.0
        raw = self.initial_delay * (self.backoff_factor ** (attempt - 2))
        capped = min(raw, self.max_delay)
        if self.jitter > 0:
            jitter = random.uniform(-self.jitter, self.jitter) * capped
            capped = max(0.0, capped + jitter)
        return capped


async def retry_async(
    operation: Callable[[], Awaitable[T]],
    *,
    policy: RetryPolicy = RetryPolicy(),
    on_retry: Callable[[int, BaseException], None] | None = None,
) -> T:
    """Run ``operation`` with retry according to ``policy``.

    Re-raises the last exception after exhausting attempts. The
    ``on_retry`` callback is invoked between attempts with
    ``(attempt_number, exception)`` — useful for metrics and logging.
    """
    last_exc: BaseException | None = None
    for attempt in range(1, policy.max_attempts + 1):
        delay = policy.delay_for(attempt)
        if delay > 0:
            await asyncio.sleep(delay)
        try:
            return await operation()
        except policy.retry_on as e:
            last_exc = e
            if on_retry is not None:
                on_retry(attempt, e)
            if attempt == policy.max_attempts:
                raise
    # Unreachable — the loop either returns or raises — but keeps type-checkers happy.
    assert last_exc is not None
    raise last_exc
