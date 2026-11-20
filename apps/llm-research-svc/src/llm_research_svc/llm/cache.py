"""Reproducibility/cost cache for LLM classifications.

Keyed by ``(model_id, prompt_version, source_hashes, tag)`` so that the same
source material re-classified with the same pinned model + prompt returns the
identical structured result without a second (paid, non-deterministic) call.
This is what turns a stochastic LLM into a reproducible, auditable function of
its inputs.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Protocol


def make_cache_key(
    *,
    model_id: str,
    prompt_version: str,
    source_hashes: list[str],
    tag: str,
) -> str:
    """Deterministic cache key. ``tag`` distinguishes classify vs critique."""
    material = "|".join([model_id, prompt_version, tag, *sorted(source_hashes)])
    digest = hashlib.sha256(material.encode()).hexdigest()
    return f"llm_research:{tag}:{digest}"


class Cache(Protocol):
    """Minimal async cache interface."""

    async def get(self, key: str) -> dict[str, Any] | None: ...

    async def set(self, key: str, value: dict[str, Any], ttl_s: int) -> None: ...


class InMemoryCache:
    """Process-local cache (tests + single-process fallback)."""

    def __init__(self) -> None:
        self._store: dict[str, dict[str, Any]] = {}

    async def get(self, key: str) -> dict[str, Any] | None:
        return self._store.get(key)

    async def set(self, key: str, value: dict[str, Any], ttl_s: int) -> None:
        # TTL is a no-op in-process; the store is bounded by process lifetime.
        self._store[key] = value


class RedisCache:
    """Redis-backed cache for cross-process/restart reproducibility."""

    def __init__(self, redis: Any) -> None:
        # ``redis`` is a redis.asyncio.Redis; injected so it stays mockable.
        self._redis = redis

    async def get(self, key: str) -> dict[str, Any] | None:
        raw = await self._redis.get(key)
        if raw is None:
            return None
        parsed: dict[str, Any] = json.loads(raw)
        return parsed

    async def set(self, key: str, value: dict[str, Any], ttl_s: int) -> None:
        await self._redis.set(key, json.dumps(value), ex=ttl_s)
