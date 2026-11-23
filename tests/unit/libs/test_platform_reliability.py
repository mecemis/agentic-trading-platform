"""Unit tests for platform-reliability (idempotency, retry, breaker, freshness)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import fakeredis.aioredis
import pytest
from platform_reliability import (
    CircuitBreaker,
    CircuitBreakerOpen,
    CircuitState,
    FreshnessGuard,
    InMemoryIdempotencyStore,
    RedisIdempotencyStore,
    RetryPolicy,
    StaleDataError,
    retry_async,
)

# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    @pytest.mark.asyncio
    async def test_first_reserve_wins(self) -> None:
        store = InMemoryIdempotencyStore()
        assert await store.reserve("k1", ttl_seconds=60.0) is True
        assert await store.reserve("k1", ttl_seconds=60.0) is False

    @pytest.mark.asyncio
    async def test_store_and_get_result(self) -> None:
        store = InMemoryIdempotencyStore()
        await store.reserve("k1", ttl_seconds=60.0)
        await store.store_result("k1", {"ok": True})
        assert await store.get_result("k1") == {"ok": True}

    @pytest.mark.asyncio
    async def test_get_result_none_when_unknown(self) -> None:
        store = InMemoryIdempotencyStore()
        assert await store.get_result("missing") is None


# ---------------------------------------------------------------------------
# Redis-backed idempotency (the production path)
# ---------------------------------------------------------------------------


class _RaisingRedis:
    """Minimal stub that always raises — exercises the fail-open path."""

    async def set(self, *_: Any, **__: Any) -> None:
        raise ConnectionError("redis unreachable")

    async def get(self, *_: Any, **__: Any) -> None:
        raise ConnectionError("redis unreachable")


class TestRedisIdempotency:
    @pytest.mark.asyncio
    async def test_first_reserve_wins_across_reconstructions(self) -> None:
        """A new store instance backed by the same Redis sees prior reservations.

        This is the property that justifies the Redis backend over the
        in-memory one: a live-exec restart picks up the same dedup set
        the prior process wrote.
        """
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        store_before_restart = RedisIdempotencyStore(redis=redis, service_name="test-svc", key_prefix="idem:test")
        assert await store_before_restart.reserve("k1", ttl_seconds=60.0) is True

        # Simulate a process restart — fresh store, same Redis.
        store_after_restart = RedisIdempotencyStore(redis=redis, service_name="test-svc", key_prefix="idem:test")
        assert await store_after_restart.reserve("k1", ttl_seconds=60.0) is False

    @pytest.mark.asyncio
    async def test_ttl_expiry_unblocks_reservation(self) -> None:
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        store = RedisIdempotencyStore(redis=redis, service_name="test-svc", key_prefix="idem:test")
        assert await store.reserve("k1", ttl_seconds=0.05) is True

        # Wait past TTL; the reservation should release.
        await asyncio.sleep(0.1)
        assert await store.reserve("k1", ttl_seconds=60.0) is True

    @pytest.mark.asyncio
    async def test_store_and_get_result_preserves_ttl_window(self) -> None:
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        store = RedisIdempotencyStore(redis=redis, service_name="test-svc", key_prefix="idem:test")
        await store.reserve("k1", ttl_seconds=60.0)
        await store.store_result("k1", {"ok": True, "n": 42})
        assert await store.get_result("k1") == {"ok": True, "n": 42}

    @pytest.mark.asyncio
    async def test_store_result_ignored_when_reservation_expired(self) -> None:
        """SET XX semantics — result writes no-op if the key is gone.

        Prevents a late-arriving completion from resurrecting an
        expired reservation and shadowing a later, legitimate caller.
        """
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        store = RedisIdempotencyStore(redis=redis, service_name="test-svc", key_prefix="idem:test")
        await store.reserve("k1", ttl_seconds=0.05)
        await asyncio.sleep(0.1)  # reservation expires
        await store.store_result("k1", {"ok": True})
        assert await store.get_result("k1") is None

    @pytest.mark.asyncio
    async def test_get_result_returns_none_while_reserved(self) -> None:
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        store = RedisIdempotencyStore(redis=redis, service_name="test-svc", key_prefix="idem:test")
        await store.reserve("k1", ttl_seconds=60.0)
        # reserved but no result yet — must NOT leak the sentinel
        assert await store.get_result("k1") is None

    @pytest.mark.asyncio
    async def test_reserve_fail_open_on_redis_error(self) -> None:
        """Redis outage with fail_open=True: caller sees reservation granted.

        The DB-level dedup on the order submission path is the
        authoritative safety layer — Redis is the fast-path check.
        """
        store = RedisIdempotencyStore(
            redis=_RaisingRedis(),  # type: ignore[arg-type]
            service_name="test-svc",
            key_prefix="idem:test",
            fail_open=True,
        )
        assert await store.reserve("k1", ttl_seconds=60.0) is True

    @pytest.mark.asyncio
    async def test_reserve_fail_closed_propagates_redis_error(self) -> None:
        store = RedisIdempotencyStore(
            redis=_RaisingRedis(),  # type: ignore[arg-type]
            service_name="test-svc",
            key_prefix="idem:test",
            fail_open=False,
        )
        with pytest.raises(ConnectionError):
            await store.reserve("k1", ttl_seconds=60.0)

    @pytest.mark.asyncio
    async def test_key_prefix_isolation(self) -> None:
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        live_store = RedisIdempotencyStore(redis=redis, service_name="live-exec", key_prefix="idem:live")
        paper_store = RedisIdempotencyStore(redis=redis, service_name="paper-exec", key_prefix="idem:paper")
        # Same logical key in separate namespaces — must not collide.
        assert await live_store.reserve("same-intent", ttl_seconds=60.0) is True
        assert await paper_store.reserve("same-intent", ttl_seconds=60.0) is True

    def test_key_prefix_is_required(self) -> None:
        """``key_prefix`` MUST be a required argument, not defaulted.

        A defaulted prefix is a defense-in-depth foot-gun: a future
        service that shares the production Redis and forgets to pass
        its own prefix would silently namespace-collide with the
        existing live/paper-exec callers and alias their reservations.
        Forcing the argument means every callsite has to make a
        deliberate choice. Live-exec passes ``idem:live``, paper-exec
        passes ``idem:paper`` — the contract is that every production
        caller ALWAYS specifies an env-scoped prefix.
        """
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        with pytest.raises(TypeError):
            # The whole point: this MUST raise. If the dataclass
            # default sneaks back, this assertion catches it.
            RedisIdempotencyStore(redis=redis, service_name="test-svc")  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# Retry
# ---------------------------------------------------------------------------


class TestRetry:
    @pytest.mark.asyncio
    async def test_success_on_first_call(self) -> None:
        calls = 0

        async def op() -> str:
            nonlocal calls
            calls += 1
            return "ok"

        result = await retry_async(op, policy=RetryPolicy(max_attempts=3, initial_delay=0.0))
        assert result == "ok"
        assert calls == 1

    @pytest.mark.asyncio
    async def test_eventual_success(self) -> None:
        attempts = 0

        async def op() -> str:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise ValueError("transient")
            return "ok"

        result = await retry_async(
            op,
            policy=RetryPolicy(max_attempts=5, initial_delay=0.0, jitter=0.0),
        )
        assert result == "ok"
        assert attempts == 3

    @pytest.mark.asyncio
    async def test_exhausted_raises_last(self) -> None:
        async def op() -> None:
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            await retry_async(
                op,
                policy=RetryPolicy(max_attempts=2, initial_delay=0.0, jitter=0.0),
            )

    def test_delay_for_first_attempt_is_zero(self) -> None:
        policy = RetryPolicy(max_attempts=3, initial_delay=0.2)
        assert policy.delay_for(1) == 0.0


# ---------------------------------------------------------------------------
# Circuit breaker
# ---------------------------------------------------------------------------


class TestCircuitBreaker:
    @pytest.mark.asyncio
    async def test_closed_by_default(self) -> None:
        cb = CircuitBreaker(name="test", failure_threshold=2)
        assert cb.state is CircuitState.CLOSED

    @pytest.mark.asyncio
    async def test_opens_after_failures(self) -> None:
        cb = CircuitBreaker(name="test", failure_threshold=2, reset_timeout=60.0)

        async def fail():
            raise RuntimeError("x")

        with pytest.raises(RuntimeError):
            await cb.call(fail)
        with pytest.raises(RuntimeError):
            await cb.call(fail)
        assert cb.state is CircuitState.OPEN

        async def ok():
            return 1

        with pytest.raises(CircuitBreakerOpen):
            await cb.call(ok)

    @pytest.mark.asyncio
    async def test_success_resets_failure_count(self) -> None:
        cb = CircuitBreaker(name="test", failure_threshold=3)

        async def fail():
            raise RuntimeError("x")

        async def ok():
            return "ok"

        with pytest.raises(RuntimeError):
            await cb.call(fail)
        assert await cb.call(ok) == "ok"
        # After success, a single failure should not immediately open
        with pytest.raises(RuntimeError):
            await cb.call(fail)
        assert cb.state is CircuitState.CLOSED


# ---------------------------------------------------------------------------
# Freshness
# ---------------------------------------------------------------------------


class TestFreshness:
    def test_fresh_data_passes(self) -> None:
        guard = FreshnessGuard(label="market", max_age_seconds=60.0)
        guard.check(datetime.now(UTC))

    def test_stale_data_raises(self) -> None:
        guard = FreshnessGuard(label="market", max_age_seconds=1.0)
        old = datetime.now(UTC) - timedelta(seconds=10)
        with pytest.raises(StaleDataError):
            guard.check(old)

    def test_naive_datetime_treated_as_utc(self) -> None:
        guard = FreshnessGuard(label="market", max_age_seconds=60.0)
        # Naive now() should not crash — it is normalised to UTC internally.
        guard.check(datetime.utcnow())
