"""Rate limiters: in-memory sliding-window + Redis fixed-window.

* :class:`InMemoryRateLimiter` is per-process — fine for single-replica
  deployments or where each replica's quota is intentional.
* :class:`RedisRateLimiter` is shared across processes — required for
  multi-replica deployments where a per-process limit lets a caller
  multiply their effective rate by the replica count.

Both raise :class:`RateLimitExceeded` on hit. Both expose the same
``check(key)`` semantics (sync for in-memory, async for Redis since
Redis I/O is async).
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

from platform_config import get_clock
from platform_observability import get_logger

if TYPE_CHECKING:
    from redis import asyncio as aioredis

logger = get_logger(__name__)


class RateLimitExceeded(Exception):
    """Raised when a caller exceeds the configured rate."""

    def __init__(self, key: str, limit: int, window_seconds: float) -> None:
        super().__init__(f"Rate limit exceeded for {key!r}: {limit} requests per {window_seconds}s")
        self.key = key
        self.limit = limit
        self.window_seconds = window_seconds


@dataclass
class InMemoryRateLimiter:
    """Sliding-window limiter keyed by arbitrary string (IP, subject, etc.).

    Each ``check`` call is O(dropped) thanks to the deque-based window.
    The limiter is not thread-safe — run it under asyncio, not threads.
    """

    limit: int
    window_seconds: float

    def __post_init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        """Register a hit for ``key`` or raise ``RateLimitExceeded``."""
        now = get_clock().now().timestamp()
        bucket = self._events[key]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.limit:
            raise RateLimitExceeded(key, self.limit, self.window_seconds)
        bucket.append(now)

    def reset(self, key: str | None = None) -> None:
        """Reset one or all buckets — primarily for tests."""
        if key is None:
            self._events.clear()
        else:
            self._events.pop(key, None)


@dataclass
class RedisRateLimiter:
    """Distributed rate limiter backed by Redis ``INCR`` + ``EXPIRE``.

    Implements a fixed-window algorithm: the Redis key is suffixed
    with the current window-id (``floor(now / window_seconds)``), so
    each window gets its own counter. ``INCR`` atomically increments;
    if the returned count exceeds ``limit`` we raise. The first hit
    in a window also issues ``EXPIRE NX`` so the key auto-cleans
    after ~2 windows (buffer for clock skew).

    Compared to a sliding-window implementation:

    * **Pros:** O(1) per call, single round-trip, trivial to reason
      about. Works on any Redis ≥ 5.
    * **Cons:** A caller can spike at 2× the limit at the window
      boundary (last X hits in window N + first X hits in window N+1).
      Acceptable for trade-volume protection where bounded burst is
      not a security concern.

    For a sliding-window distributed limiter, use a sorted set
    (``ZADD timestamp`` + ``ZREMRANGEBYSCORE`` + ``ZCARD``); not yet
    needed by any caller in this codebase.

    Distributed-enforcement contract
    --------------------------------
    Two ``RedisRateLimiter`` instances backed by the SAME Redis +
    same ``key_prefix`` + same ``limit`` + same ``window_seconds``
    enforce a SINGLE shared limit. This is the property that
    justifies the Redis backend over the in-memory variant. See
    :func:`tests.unit.libs.test_redis_rate_limit.test_two_instances_share_state`.

    Fail-open is the default
    ------------------------
    A Redis outage degrades to "no rate limit enforced" rather than
    "service down". The user-facing path keeps serving traffic; the
    limit re-engages when Redis recovers. Set ``fail_open=False`` for
    callers where over-rate is genuinely worse than downtime (e.g.
    abuse-protection on a public endpoint).
    """

    redis: aioredis.Redis
    limit: int
    window_seconds: float
    # Required (not defaulted) — every callsite must pick a deliberate
    # namespace. A shared default would silently namespace-collide
    # between live-exec and paper-exec or any future caller.
    key_prefix: str
    fail_open: bool = True

    def _redis_key(self, key: str, now_seconds: float) -> str:
        """Build the per-window Redis key.

        Window-id is ``floor(now / window_seconds)`` — every caller
        within the same window sees the same counter.
        """
        window_id = int(now_seconds // self.window_seconds)
        return f"{self.key_prefix}:{key}:{window_id}"

    async def check(self, key: str) -> None:
        """Register a hit for ``key`` or raise ``RateLimitExceeded``.

        Performs:
        1. INCR on the per-window key.
        2. If count == 1, EXPIRE the key with ``2 * window_seconds``
           TTL (buffer for clock skew + slow tick boundaries).
        3. If count > limit, raise.
        """
        now = get_clock().now().timestamp()
        rkey = self._redis_key(key, now)
        try:
            count = await self.redis.incr(rkey)
            if count == 1:
                # First hit in the window — set the TTL. NX would be
                # ideal but not all Redis versions support it for
                # EXPIRE; using plain EXPIRE is safe because every
                # subsequent INCR returns count > 1, so we only get
                # here on the genuine first hit.
                await self.redis.expire(
                    rkey,
                    int(self.window_seconds * 2) + 1,
                )
        except Exception as exc:  # noqa: BLE001
            if self.fail_open:
                logger.warning(
                    "redis_rate_limit_fail_open",
                    key=key,
                    key_prefix=self.key_prefix,
                    error=str(exc),
                    note=(
                        "Redis unreachable — granting request without "
                        "rate-limit enforcement. Operators should alert "
                        "on this log line."
                    ),
                )
                return
            raise

        if count > self.limit:
            raise RateLimitExceeded(key, self.limit, self.window_seconds)
