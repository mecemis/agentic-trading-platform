"""CoinGecko pacing -- calls spaced out, 429s waited out instead of given up on."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import CoinGeckoCategoryMembersAdapter, CoinGeckoDevActivityAdapter
from narrative_svc.adapters.coingecko_pacing import CoinGeckoPacer

_NOW = datetime(2026, 6, 17, tzinfo=UTC)


class _FakeTime:
    """A clock the pacer reads and a sleep that only moves it forward."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _pacer(fake: _FakeTime, **kwargs: float) -> CoinGeckoPacer:
    return CoinGeckoPacer(sleep=fake.sleep, clock=fake.clock, **kwargs)  # type: ignore[arg-type]


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.coingecko.com")


@pytest.mark.unit
async def test_consecutive_calls_are_spaced_by_the_minimum_interval() -> None:
    fake = _FakeTime()
    pacer = _pacer(fake, min_interval_s=6.0)
    client = _client(lambda r: httpx.Response(200, json=[]))

    await pacer.get(client, "/a")
    fake.now += 2.0  # the caller spent 2s on its own work
    await pacer.get(client, "/b")

    assert fake.sleeps == [4.0]


@pytest.mark.unit
async def test_a_429_waits_as_long_as_retry_after_says_then_retries() -> None:
    fake = _FakeTime()
    replies = iter([httpx.Response(429, headers={"Retry-After": "45"}), httpx.Response(200, json=[{"id": "x"}])])
    client = _client(lambda r: next(replies))

    resp = await _pacer(fake, min_interval_s=0.0).get(client, "/a")

    assert resp.status_code == 200
    assert 45.0 in fake.sleeps


@pytest.mark.unit
async def test_a_429_without_retry_after_waits_a_full_window() -> None:
    fake = _FakeTime()
    replies = iter([httpx.Response(429), httpx.Response(200, json=[])])
    client = _client(lambda r: next(replies))

    await _pacer(fake, min_interval_s=0.0, rate_limit_wait_s=60.0).get(client, "/a")

    assert fake.sleeps == [60.0]


@pytest.mark.unit
async def test_a_silly_retry_after_is_capped() -> None:
    fake = _FakeTime()
    replies = iter([httpx.Response(429, headers={"Retry-After": "86400"}), httpx.Response(200, json=[])])
    client = _client(lambda r: next(replies))

    await _pacer(fake, min_interval_s=0.0, max_wait_s=120.0).get(client, "/a")

    assert fake.sleeps == [120.0]


@pytest.mark.unit
async def test_it_gives_up_after_the_retry_budget_and_returns_the_429() -> None:
    fake = _FakeTime()
    client = _client(lambda r: httpx.Response(429))

    resp = await _pacer(fake, min_interval_s=0.0, max_retries=3).get(client, "/a")

    assert resp.status_code == 429
    assert len(fake.sleeps) == 2  # waits between the 3 tries, none after the last


@pytest.mark.unit
async def test_both_adapters_share_one_pacer_and_get_every_category_through_a_rate_limit() -> None:
    # The free tier refuses every other call: with a pacer that waits the
    # refusal out, every category and every token still comes back.
    fake = _FakeTime()
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] % 2 == 1:
            return httpx.Response(429)
        if "/coins/markets" in req.url.path:
            cat = req.url.params.get("category")
            return httpx.Response(200, json=[{"id": f"{cat}-coin", "market_cap": 1e9}])
        return httpx.Response(200, json={"developer_data": {"commit_count_4_weeks": 12}})

    client = _client(handler)
    pacer = _pacer(fake, min_interval_s=6.0)
    members = await CoinGeckoCategoryMembersAdapter(client, ["ai", "depin", "rwa"], pacer=pacer).fetch(_NOW)
    dev = await CoinGeckoDevActivityAdapter(client, ["uniswap", "aave"], pacer=pacer).fetch(_NOW)

    assert {o.entity_id for o in members if o.entity_type == "narrative_members"} == {"ai", "depin", "rwa"}
    assert {o.entity_id for o in dev} == {"uniswap", "aave"}
