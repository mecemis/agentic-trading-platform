"""Thin httpx async wrapper for the risk-engine HTTP gate."""

from __future__ import annotations

import httpx

from platform_risk.contracts import RiskRequest, RiskResponse


class RiskEngineClient:
    """Synchronous (per-call) HTTP client for risk-engine /api/v1/risk/evaluate."""

    def __init__(self, *, base_url: str, timeout_seconds: float) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = httpx.Timeout(timeout_seconds)

    async def evaluate(self, request: RiskRequest) -> RiskResponse:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/api/v1/risk/evaluate",
                json=request.model_dump(mode="json"),
            )
            resp.raise_for_status()
            return RiskResponse.model_validate(resp.json())
