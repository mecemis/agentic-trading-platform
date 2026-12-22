"""The runner's reads of the registry, market-data and portfolio-state, and its call to the risk gate.

All four are read paths or the risk gate itself: the registry list, the
candle and portfolio reads and ``POST /risk/evaluate`` take no token. The
runner holds no credential, so it cannot change a strategy, a stage or a
position by any route other than an intent the risk gate approved.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from platform_risk.contracts import RiskRequest, RiskResponse
from strategy_runner_svc.decision import Bar
from strategy_runner_svc.tick import ENVIRONMENT, Position

#: Registry page size (its maximum) and a bound on pages read per tick.
_PAGE_LIMIT = 200
_MAX_PAGES = 20


class UpstreamError(RuntimeError):
    """A downstream answered with an error or could not be reached."""


class Downstreams:
    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        registry_url: str,
        market_data_url: str,
        portfolio_url: str,
        risk_url: str,
    ) -> None:
        self._http = http
        self._registry = registry_url.rstrip("/")
        self._market = market_data_url.rstrip("/")
        self._portfolio = portfolio_url.rstrip("/")
        self._risk = risk_url.rstrip("/")

    async def _get(self, service: str, url: str, params: dict[str, Any]) -> Any:
        try:
            response = await self._http.get(url, params=params)
            response.raise_for_status()
        except httpx.HTTPError as e:
            raise UpstreamError(f"{service}: {e}") from e
        return response.json()

    async def approved_strategies(self) -> list[dict[str, Any]]:
        strategies: list[dict[str, Any]] = []
        for page in range(1, _MAX_PAGES + 1):
            body = await self._get(
                "strategy-registry",
                f"{self._registry}/api/v1/strategies/",
                {"stage": "approved", "page": page, "limit": _PAGE_LIMIT},
            )
            items = body.get("items") or []
            strategies.extend(items)
            if not items or len(strategies) >= int(body.get("total", 0)):
                break
        return strategies

    async def strategy(self, strategy_id: str) -> dict[str, Any] | None:
        """One strategy by id, whatever its stage; None when the registry has no such strategy."""
        try:
            response = await self._http.get(f"{self._registry}/api/v1/strategies/{strategy_id}")
            if response.status_code == httpx.codes.NOT_FOUND:
                return None
            response.raise_for_status()
        except httpx.HTTPError as e:
            raise UpstreamError(f"strategy-registry: {e}") from e
        body: dict[str, Any] = response.json()
        return body

    async def closed_bars(self, symbol: str, interval: str, limit: int) -> list[Bar]:
        body = await self._get(
            "market-data",
            f"{self._market}/api/v1/candles",
            {"symbol": symbol, "interval": interval, "limit": limit},
        )
        return [
            Bar(
                open_time=datetime.fromtimestamp(int(c["t"]), tz=UTC),
                open=float(c["o"]),
                high=float(c["h"]),
                low=float(c["l"]),
                close=float(c["c"]),
                volume=float(c["v"]),
            )
            for c in body.get("candles") or []
        ]

    async def position_of(self, strategy_id: str, symbol: str) -> Position | None:
        rows = await self._get(
            "portfolio-state",
            f"{self._portfolio}/api/v1/portfolio/positions",
            {"environment": ENVIRONMENT, "symbol": symbol, "strategy_id": strategy_id},
        )
        for row in rows:
            quantity = float(row.get("quantity") or 0.0)
            if row.get("side") in ("long", "short") and quantity > 0:
                return Position(side=str(row["side"]), quantity=quantity)
        return None

    async def paper_equity(self) -> float:
        body = await self._get(
            "portfolio-state", f"{self._portfolio}/api/v1/portfolio/equity", {"environment": ENVIRONMENT}
        )
        return float(body.get("total_equity") or 0.0)

    async def evaluate(self, request: RiskRequest) -> RiskResponse:
        try:
            response = await self._http.post(f"{self._risk}/api/v1/risk/evaluate", json=request.model_dump(mode="json"))
            response.raise_for_status()
        except httpx.HTTPError as e:
            raise UpstreamError(f"risk-engine: {e}") from e
        return RiskResponse.model_validate(response.json())
