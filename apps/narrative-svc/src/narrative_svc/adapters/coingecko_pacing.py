"""Pacing for CoinGecko's free tier, shared by every adapter that drills into it.

The public API allows a handful of calls a minute and answers the rest with a
429 that clears only when its window does. The category-members drill fires its
calls back to back, so without pacing most of them were refused and skipped.
The pacer spaces the calls out and waits a refusal out (``Retry-After`` when
CoinGecko sends one, a full window otherwise) before trying again. Share one
instance across every CoinGecko drill in a cycle, so the spacing covers them all.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

import httpx

#: Spacing between calls: ~10 a minute, inside the free tier's budget.
DEFAULT_MIN_INTERVAL_S = 6.0
#: How long to wait out a 429 that carries no ``Retry-After``: one window.
DEFAULT_RATE_LIMIT_WAIT_S = 60.0
#: Never wait longer than this on one refusal, whatever the header says.
DEFAULT_MAX_WAIT_S = 120.0
DEFAULT_MAX_RETRIES = 3

_TOO_MANY_REQUESTS = 429


class CoinGeckoPacer:
    """Spaces calls by ``min_interval_s`` and retries a 429 after waiting it out."""

    def __init__(
        self,
        *,
        min_interval_s: float = DEFAULT_MIN_INTERVAL_S,
        rate_limit_wait_s: float = DEFAULT_RATE_LIMIT_WAIT_S,
        max_wait_s: float = DEFAULT_MAX_WAIT_S,
        max_retries: int = DEFAULT_MAX_RETRIES,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._min_interval_s = min_interval_s
        self._rate_limit_wait_s = rate_limit_wait_s
        self._max_wait_s = max_wait_s
        self._max_retries = max(1, max_retries)
        self._sleep = sleep
        self._clock = clock
        self._last_call: float | None = None

    async def get(self, client: httpx.AsyncClient, url: str) -> httpx.Response:
        """GET ``url``; the last response comes back, a 429 included once retries run out."""
        resp: httpx.Response | None = None
        for attempt in range(self._max_retries):
            await self._wait_turn()
            resp = await client.get(url)
            if resp.status_code != _TOO_MANY_REQUESTS or attempt == self._max_retries - 1:
                return resp
            await self._sleep(self._refusal_wait(resp))
            # The wait just served as the spacing too.
            self._last_call = None
        assert resp is not None  # the loop runs at least once
        return resp

    async def _wait_turn(self) -> None:
        if self._last_call is not None:
            remaining = self._min_interval_s - (self._clock() - self._last_call)
            if remaining > 0:
                await self._sleep(remaining)
        self._last_call = self._clock()

    def _refusal_wait(self, resp: httpx.Response) -> float:
        header = resp.headers.get("Retry-After", "")
        try:
            wait = float(header)
        except ValueError:
            wait = self._rate_limit_wait_s
        return min(max(wait, 0.0), self._max_wait_s)
