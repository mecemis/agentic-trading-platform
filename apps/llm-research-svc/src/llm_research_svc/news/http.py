"""Polite HTTP fetching for the news feature.

One shared :class:`HttpxFetcher` serves the index poll, robots.txt lookups and
article-body extraction, so the politeness throttle (min interval between any
two outbound requests) is global. Size is capped by streaming and aborting —
a huge page cannot balloon memory. The protocol is injected everywhere so
tests never touch the network.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

import httpx


@dataclass(frozen=True, slots=True)
class FetchResult:
    """Outcome of one GET. ``truncated`` marks a response over the size cap."""

    status_code: int
    text: str
    final_url: str
    content_type: str = ""
    truncated: bool = False


class HttpFetcher(Protocol):
    """Minimal async GET interface the news components depend on."""

    async def get(self, url: str) -> FetchResult:
        """Fetch ``url`` and return the (possibly truncated) text body."""
        ...


class HttpxFetcher:
    """httpx-backed fetcher: honest UA, timeout, size cap, global min-interval."""

    def __init__(
        self,
        *,
        user_agent: str,
        timeout_s: float = 15.0,
        max_bytes: int = 2_000_000,
        min_interval_s: float = 1.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._user_agent = user_agent
        self._timeout_s = timeout_s
        self._max_bytes = max_bytes
        self._min_interval_s = min_interval_s
        self._client = client
        self._throttle = asyncio.Lock()
        self._last_request_at = 0.0

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                headers={"User-Agent": self._user_agent},
                timeout=self._timeout_s,
                follow_redirects=True,
            )
        return self._client

    async def _respect_min_interval(self) -> None:
        async with self._throttle:
            loop = asyncio.get_running_loop()
            wait = self._last_request_at + self._min_interval_s - loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request_at = loop.time()

    async def get(self, url: str) -> FetchResult:
        await self._respect_min_interval()
        client = self._get_client()
        async with client.stream("GET", url) as response:
            chunks: list[bytes] = []
            size = 0
            truncated = False
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > self._max_bytes:
                    truncated = True
                    break
                chunks.append(chunk)
            body = b"".join(chunks)
            encoding = response.charset_encoding or "utf-8"
            return FetchResult(
                status_code=response.status_code,
                text=body.decode(encoding, errors="replace"),
                final_url=str(response.url),
                content_type=response.headers.get("content-type", ""),
                truncated=truncated,
            )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
