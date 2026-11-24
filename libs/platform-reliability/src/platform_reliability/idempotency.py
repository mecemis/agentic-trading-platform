"""Idempotency key storage.

Used to protect against duplicate event processing and duplicate
order submissions. The interface is async-first and intentionally
narrow: a Protocol with three methods so implementations can back
it with Redis, Postgres, or in-memory for tests.

Semantics:
  - ``reserve(key, ttl)`` — atomically claim the key. Returns False if
    already claimed (duplicate). True means this caller is authoritative
    for processing the operation.
  - ``store_result(key, result)`` — persist the result so a retry can
    fetch the cached response instead of re-executing.
  - ``get_result(key)`` — look up a previously-stored result.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Protocol

from platform_config import get_clock
from platform_observability import get_logger
from platform_observability.metrics import idempotency_hits_total

if TYPE_CHECKING:
    import redis.asyncio as aioredis

logger = get_logger(__name__)


class IdempotencyStore(Protocol):
    async def reserve(self, key: str, ttl_seconds: float) -> bool: ...
    async def store_result(self, key: str, result: Any) -> None: ...
    async def get_result(self, key: str) -> Any | None: ...


@dataclass
class _Entry:
    expires_at: float
    result: Any = None
    has_result: bool = False


@dataclass
class InMemoryIdempotencyStore:
    """Single-process idempotency store suitable for tests and sidecars.

    For distributed services you want a shared backend; this class
    exists so the contract is testable without spinning up Redis.
    """

    _entries: dict[str, _Entry] = field(default_factory=dict)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def reserve(self, key: str, ttl_seconds: float) -> bool:
        now = get_clock().now().timestamp()
        async with self._lock:
            existing = self._entries.get(key)
            if existing and existing.expires_at > now:
                return False
            self._entries[key] = _Entry(expires_at=now + ttl_seconds)
            return True

    async def store_result(self, key: str, result: Any) -> None:
        async with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return
            entry.result = result
            entry.has_result = True

    async def get_result(self, key: str) -> Any | None:
        now = get_clock().now().timestamp()
        async with self._lock:
            entry = self._entries.get(key)
            if entry is None or entry.expires_at <= now:
                return None
            return entry.result if entry.has_result else None


@dataclass
class RedisIdempotencyStore:
    """Redis-backed idempotency store — durable across process restarts.

    This is the production-grade backing for the :class:`IdempotencyStore`
    protocol. Reservations persist in Redis with a TTL so an execution service
    restart picking up a redelivered NATS intent sees the same dedup set
    the prior process wrote, rather than a blank in-memory map.

    Key layout:
        ``{key_prefix}:{key}`` — a single Redis string per logical key.
        Value is the sentinel :data:`_RESERVED_MARKER` after ``reserve``
        and the JSON-encoded result after ``store_result``.

    Fail-open policy
    ----------------
    Redis outages must NOT halt the critical path. When ``fail_open`` is
    True (the default) any Redis exception during ``reserve`` is logged,
    the ``idempotency_hits_total{outcome="redis_error_fail_open"}``
    counter is incremented, and the reservation is treated as granted.
    This is safe because every production caller (execution order
    submission, paper-exec) has a second, authoritative dedup layer —
    the ``(environment, client_order_id)`` unique constraint on the
    orders table plus ``ON CONFLICT DO NOTHING`` on insert. Redis is
    the fast-path check; the DB is the correctness boundary.

    For callers that do NOT have a DB-level dedup (audit publishers,
    future webhook handlers) construct with ``fail_open=False`` so a
    Redis outage raises and the caller can decide fail-closed.
    """

    redis: aioredis.Redis
    service_name: str
    # Required (not defaulted) so every callsite makes a deliberate
    # namespace choice. A defaulted ``"idem"`` prefix is a defense-
    # in-depth foot-gun: a service that shares the production Redis
    # and forgets to pass its own prefix would silently collide with
    # existing execution services reservations and alias them.
    # Live-exec passes ``"idem:live"``, paper-exec passes
    # ``"idem:paper"`` — the contract is "always env-scope your
    # namespace, no exceptions".
    key_prefix: str
    fail_open: bool = True

    _RESERVED_MARKER: ClassVar[str] = "__RESERVED__"

    def _k(self, key: str) -> str:
        return f"{self.key_prefix}:{key}"

    async def reserve(self, key: str, ttl_seconds: float) -> bool:
        """Atomically claim *key*. Return True if claimed, False if duplicate.

        On Redis errors with ``fail_open=True`` returns True and lets the
        caller proceed — the DB-level dedup is the correctness boundary.
        With ``fail_open=False`` the exception propagates.
        """
        # Redis EX is seconds (int); PX is ms (int). Use PX so sub-second
        # TTLs (used by some tests) survive the round-trip.
        ttl_ms = max(1, int(ttl_seconds * 1000))
        try:
            ok = await self.redis.set(
                self._k(key),
                self._RESERVED_MARKER,
                nx=True,
                px=ttl_ms,
            )
        except Exception as exc:
            idempotency_hits_total.labels(
                service=self.service_name,
                outcome="redis_error_fail_open" if self.fail_open else "redis_error",
            ).inc()
            logger.error(
                "redis_idempotency_reserve_failed",
                key=key,
                error=str(exc),
                fail_open=self.fail_open,
            )
            if self.fail_open:
                return True
            raise
        claimed = bool(ok)
        idempotency_hits_total.labels(
            service=self.service_name,
            outcome="reserved" if claimed else "duplicate",
        ).inc()
        return claimed

    async def store_result(self, key: str, result: Any) -> None:
        """Cache *result* under *key*, preserving the reservation's TTL.

        Uses ``SET ... XX KEEPTTL`` so we overwrite only if the reservation
        still exists; if it has expired the write is a no-op. Serialization
        is JSON with ``default=str`` so Decimal / datetime values round-trip
        as strings — callers that need structured types back must parse.
        """
        try:
            serialized = json.dumps(result, default=str)
        except (TypeError, ValueError) as exc:
            logger.warning(
                "redis_idempotency_store_result_unserializable",
                key=key,
                error=str(exc),
            )
            return
        try:
            await self.redis.set(
                self._k(key),
                serialized,
                xx=True,
                keepttl=True,
            )
        except Exception as exc:
            logger.error(
                "redis_idempotency_store_result_failed",
                key=key,
                error=str(exc),
            )
            if not self.fail_open:
                raise

    async def get_result(self, key: str) -> Any | None:
        """Return the cached result, or ``None`` if unreserved / unexpired-but-no-result."""
        try:
            raw = await self.redis.get(self._k(key))
        except Exception as exc:
            logger.error(
                "redis_idempotency_get_result_failed",
                key=key,
                error=str(exc),
            )
            if self.fail_open:
                return None
            raise
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        if raw == self._RESERVED_MARKER:
            return None
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            logger.warning(
                "redis_idempotency_get_result_unparseable",
                key=key,
                raw=raw[:200] if isinstance(raw, str) else raw,
            )
            return None
