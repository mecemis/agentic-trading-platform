"""Context for the equity sector analyses: the measured board plus headlines.

Deliberately recomputes nothing. The sector board and the per-sector company
table come from market-data-svc over HTTP — the same payloads the dashboard
renders — so the narrative and the table the operator is looking at cannot
disagree about the same number at the same instant.

Headlines are added best-effort. A sector call that cites a story the price data
does not show is the interesting case; a news outage must degrade the prompt,
never fail the request.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from llm_research_svc.news.store import PostgresNewsStore
from platform_observability import get_logger

logger = get_logger(__name__)

_TIMEOUT_S = 20.0
_NEWS_LIMIT = 25


class EquitySectorContextError(RuntimeError):
    """The measured view is unavailable (maps to HTTP 503/404)."""


@dataclass(frozen=True)
class SectorBoardContext:
    """Every tracked sector and theme, as measured."""

    generated_at: str
    benchmark: str
    benchmark_returns: dict[str, Any]
    coverage: dict[str, Any]
    sectors: tuple[dict[str, Any], ...]
    news: tuple[dict[str, Any], ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class SectorCompaniesContext:
    """One sector's aggregate plus its ranked members."""

    sector: dict[str, Any]
    companies: tuple[dict[str, Any], ...]
    generated_at: str
    news: tuple[dict[str, Any], ...] = field(default_factory=tuple)


class EquitySectorContextBuilder:
    """Fetches the measured views and the headlines that go with them."""

    def __init__(self, *, news_store: PostgresNewsStore | None, market_data_url: str) -> None:
        self._news_store = news_store
        self._market_data_url = market_data_url.rstrip("/")

    async def _get(self, path: str) -> dict[str, Any]:
        url = f"{self._market_data_url}{path}"
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
                response = await client.get(url)
        except httpx.HTTPError as exc:
            raise EquitySectorContextError(f"market-data-svc unreachable: {exc}") from exc
        if response.status_code == 404:
            raise EquitySectorContextError("no such sector")
        if response.status_code == 503:
            raise EquitySectorContextError(
                "the sector view has not been rendered yet — the daily cycle has not completed"
            )
        if response.status_code >= 400:
            raise EquitySectorContextError(f"sector view failed: {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict):
            raise EquitySectorContextError("unexpected sector payload")
        return payload

    async def _news(self, asset: str | None = None) -> tuple[dict[str, Any], ...]:
        """Recent headlines. Absence is normal and never fatal."""
        if self._news_store is None:
            return ()
        try:
            articles = await self._news_store.list_articles(
                asset=asset, include_broad=True, limit=_NEWS_LIMIT, before=None
            )
        except Exception as exc:  # noqa: BLE001 — colour only, never a failure
            logger.warning("equity_sector_news_fetch_failed", asset=asset, error=str(exc))
            return ()
        return tuple(articles)

    async def build_board(self) -> SectorBoardContext:
        payload = await self._get("/api/v1/equity-sectors")
        return SectorBoardContext(
            generated_at=str(payload.get("snapshot_at") or payload.get("generated_at") or ""),
            benchmark=str(payload.get("benchmark") or "SPY"),
            benchmark_returns=payload.get("benchmark_returns") or {},
            coverage=payload.get("coverage") or {},
            sectors=tuple(payload.get("sectors") or ()),
            news=await self._news(),
        )

    async def build_companies(self, sector_key: str) -> SectorCompaniesContext:
        payload = await self._get(f"/api/v1/equity-sectors/{sector_key}")
        companies = tuple(payload.get("companies") or ())
        return SectorCompaniesContext(
            sector=payload.get("sector") or {},
            companies=companies,
            generated_at=str(payload.get("snapshot_at") or payload.get("generated_at") or ""),
            news=await self._news(),
        )
