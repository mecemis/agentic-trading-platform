"""Unit tests for ``RedisRateLimiter``.

The Redis-backed rate limiter shares the ``check(key)`` interface
with :class:`InMemoryRateLimiter` but enforces limits ACROSS
processes, which the in-memory variant cannot. This is required for
multi-replica deployments where a per-process limit lets a caller
multiply their effective rate by the replica count.

Algorithm: fixed-window via ``INCR`` + ``EXPIRE NX``. The Redis key
is namespaced by ``key_prefix`` (per-service, per-environment) and
suffixed with the current window-id (``floor(now / window_seconds)``).
The first hit in a window sets the TTL; subsequent hits just INCR.
At window roll-over the key auto-expires and the count starts over.

Compared to a sliding-window implementation, fixed-window can let a
caller spike at 2× the limit at the boundary (last X hits in window
N + first X hits in window N+1). Acceptable for our use case
(trade-volume protection, not security boundary).

Tests use ``fakeredis.aioredis`` so no real Redis required.
"""

from __future__ import annotations

import asyncio

import fakeredis.aioredis
import pytest
from platform_security import RateLimitExceeded
from platform_security.rate_limit import RedisRateLimiter


@pytest.mark.unit
class TestRedisRateLimiter:
    @pytest.mark.asyncio
    async def test_under_limit_passes(self) -> None:
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        rl = RedisRateLimiter(
            redis=redis,
            limit=3,
            window_seconds=60.0,
            key_prefix="ratelimit:test",
        )
        await rl.check("user-a")
        await rl.check("user-a")
        await rl.check("user-a")

    @pytest.mark.asyncio
    async def test_over_limit_raises(self) -> None:
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        rl = RedisRateLimiter(
            redis=redis,
            limit=2,
            window_seconds=60.0,
            key_prefix="ratelimit:test",
        )
        await rl.check("user-a")
        await rl.check("user-a")
        with pytest.raises(RateLimitExceeded) as exc_info:
            await rl.check("user-a")
        # The exception must carry the key + limit + window so log
        # entries can correlate with the offending caller.
        assert exc_info.value.key == "user-a"
        assert exc_info.value.limit == 2
        assert exc_info.value.window_seconds == 60.0

    @pytest.mark.asyncio
    async def test_separate_keys_are_independent(self) -> None:
        """The whole point of the limiter — distinct callers don't
        share buckets."""
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        rl = RedisRateLimiter(
            redis=redis,
            limit=1,
            window_seconds=60.0,
            key_prefix="ratelimit:test",
        )
        await rl.check("user-a")
        await rl.check("user-b")  # different key must not be limited

    @pytest.mark.asyncio
    async def test_two_instances_share_state(self) -> None:
        """Distributed-enforcement contract: two limiter instances
        backed by the SAME Redis must enforce the same limit across
        them. This is what the in-memory variant cannot do and the
        whole reason this class exists.
        """
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        rl_a = RedisRateLimiter(
            redis=redis,
            limit=2,
            window_seconds=60.0,
            key_prefix="ratelimit:test",
        )
        rl_b = RedisRateLimiter(
            redis=redis,
            limit=2,
            window_seconds=60.0,
            key_prefix="ratelimit:test",
        )
        await rl_a.check("user-a")  # 1st via instance A
        await rl_b.check("user-a")  # 2nd via instance B
        with pytest.raises(RateLimitExceeded):
            await rl_a.check("user-a")  # 3rd hit — must be rejected

    @pytest.mark.asyncio
    async def test_distinct_prefixes_isolate_namespaces(self) -> None:
        """Two services sharing the same Redis must NOT share buckets
        when configured with distinct ``key_prefix`` values."""
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        rl_live = RedisRateLimiter(
            redis=redis,
            limit=1,
            window_seconds=60.0,
            key_prefix="ratelimit:live-exec",
        )
        rl_paper = RedisRateLimiter(
            redis=redis,
            limit=1,
            window_seconds=60.0,
            key_prefix="ratelimit:paper-exec",
        )
        await rl_live.check("user-a")
        await rl_paper.check("user-a")  # different prefix → independent

    @pytest.mark.asyncio
    async def test_window_rolls_over(self) -> None:
        """A short TTL test — the window expires and the count resets.

        Uses a sub-second window so the test runs fast. The wait
        between windows is intentionally generous (~3× window length)
        because the fake-redis EXPIRE granularity + asyncio.sleep
        scheduling jitter can otherwise produce a flaky pass on slow
        runners.
        """
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        rl = RedisRateLimiter(
            redis=redis,
            limit=1,
            window_seconds=0.1,
            key_prefix="ratelimit:test",
        )
        await rl.check("user-a")
        with pytest.raises(RateLimitExceeded):
            await rl.check("user-a")
        # Wait past window; the next check must succeed. Generous
        # buffer so we cross the next window-id boundary deterministically.
        await asyncio.sleep(0.3)
        await rl.check("user-a")

    @pytest.mark.asyncio
    async def test_fail_open_on_redis_error(self) -> None:
        """Fail-open default: a Redis outage MUST NOT halt the API.

        Like the idempotency store, the rate limiter is advisory
        protection on the user-facing path. A Redis blip should
        degrade us to "no rate limit enforced" rather than "service
        down". Operators can flip ``fail_open=False`` for callers
        that genuinely need fail-closed (e.g. a security boundary
        where over-rate is worse than downtime)."""

        class _RaisingRedis:
            async def incr(self, *a, **kw):  # noqa: ARG002
                raise ConnectionError("redis down")

            async def expire(self, *a, **kw):  # noqa: ARG002
                raise ConnectionError("redis down")

        rl = RedisRateLimiter(
            redis=_RaisingRedis(),  # type: ignore[arg-type]
            limit=1,
            window_seconds=60.0,
            key_prefix="ratelimit:test",
            fail_open=True,
        )
        # Many calls — must NOT raise even though Redis is dead.
        for _ in range(10):
            await rl.check("user-a")

    @pytest.mark.asyncio
    async def test_fail_closed_propagates_redis_error(self) -> None:
        """Opt-in: ``fail_open=False`` raises on Redis errors."""

        class _RaisingRedis:
            async def incr(self, *a, **kw):  # noqa: ARG002
                raise ConnectionError("redis down")

            async def expire(self, *a, **kw):  # noqa: ARG002
                raise ConnectionError("redis down")

        rl = RedisRateLimiter(
            redis=_RaisingRedis(),  # type: ignore[arg-type]
            limit=1,
            window_seconds=60.0,
            key_prefix="ratelimit:test",
            fail_open=False,
        )
        with pytest.raises(ConnectionError):
            await rl.check("user-a")
