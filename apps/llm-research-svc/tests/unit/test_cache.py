"""Unit tests for the LLM cache key + in-memory store."""

from __future__ import annotations

import pytest
from llm_research_svc.llm.cache import InMemoryCache, make_cache_key


def test_cache_key_is_deterministic_and_order_independent():
    k1 = make_cache_key(model_id="m", prompt_version="v1", source_hashes=["a", "b"], tag="classify")
    k2 = make_cache_key(model_id="m", prompt_version="v1", source_hashes=["b", "a"], tag="classify")
    assert k1 == k2  # sorted internally


def test_cache_key_varies_by_model_prompt_and_tag():
    base = dict(prompt_version="v1", source_hashes=["a"], tag="classify")
    assert make_cache_key(model_id="m1", **base) != make_cache_key(model_id="m2", **base)
    assert make_cache_key(model_id="m", prompt_version="v1", source_hashes=["a"], tag="classify") != make_cache_key(
        model_id="m", prompt_version="v2", source_hashes=["a"], tag="classify"
    )
    assert make_cache_key(model_id="m", prompt_version="v1", source_hashes=["a"], tag="classify") != make_cache_key(
        model_id="m", prompt_version="v1", source_hashes=["a"], tag="critique"
    )


@pytest.mark.asyncio
async def test_in_memory_cache_roundtrip():
    c = InMemoryCache()
    assert await c.get("k") is None
    await c.set("k", {"x": 1}, ttl_s=60)
    assert await c.get("k") == {"x": 1}
