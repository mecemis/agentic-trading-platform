"""promotion-svc's reads from backtest-engine and its stage writes to the registry.

Both go through one HTTP client that signs each request with promotion-svc's
own service token (role ``promotion``): the registry accepts a stage only from
that role, after the gates pass here.
"""

from __future__ import annotations

from typing import Any, Protocol

import httpx

#: Runs of a family looked at for the DSR cohort, newest first.
FAMILY_RUNS_LIMIT = 200


class UpstreamError(RuntimeError):
    """A service promotion-svc depends on did not answer as expected."""

    def __init__(self, service: str, detail: str) -> None:
        super().__init__(f"{service}: {detail}")
        self.service = service
        self.detail = detail


class EvidenceNotReadyError(RuntimeError):
    """The named backtest run exists but has no result yet."""


class Registry(Protocol):
    async def get_strategy(self, strategy_id: str) -> dict[str, Any] | None: ...

    async def record_stage(
        self,
        strategy_id: str,
        stage: str,
        *,
        promoted_by: str,
        notes: str | None,
        gate_checks: dict[str, Any],
        evaluation_summary: dict[str, Any],
    ) -> None: ...


class Backtests(Protocol):
    async def get_result(self, job_id: str) -> dict[str, Any] | None: ...

    async def family_runs(self, family: str) -> list[dict[str, Any]]: ...


def _detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return f"HTTP {resp.status_code}"
    detail = body.get("detail") if isinstance(body, dict) else None
    return f"HTTP {resp.status_code}: {detail}" if detail else f"HTTP {resp.status_code}"


class HttpRegistry:
    """The strategy registry over HTTP."""

    def __init__(self, http: httpx.AsyncClient, base_url: str) -> None:
        self._http = http
        self._base = base_url.rstrip("/")

    async def get_strategy(self, strategy_id: str) -> dict[str, Any] | None:
        try:
            resp = await self._http.get(f"{self._base}/api/v1/strategies/{strategy_id}")
        except httpx.HTTPError as e:
            raise UpstreamError("strategy-registry", repr(e)) from e
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            raise UpstreamError("strategy-registry", _detail(resp))
        return dict(resp.json())

    async def record_stage(
        self,
        strategy_id: str,
        stage: str,
        *,
        promoted_by: str,
        notes: str | None,
        gate_checks: dict[str, Any],
        evaluation_summary: dict[str, Any],
    ) -> None:
        body = {
            "target_stage": stage,
            "promoted_by": promoted_by,
            "notes": notes,
            "gate_checks": gate_checks,
            "evaluation_summary": evaluation_summary,
        }
        try:
            resp = await self._http.post(f"{self._base}/api/v1/strategies/{strategy_id}/promote", json=body)
        except httpx.HTTPError as e:
            raise UpstreamError("strategy-registry", repr(e)) from e
        if resp.status_code not in (200, 201):
            raise UpstreamError("strategy-registry", _detail(resp))


class HttpBacktests:
    """backtest-engine's operator job API over HTTP (read only)."""

    def __init__(self, http: httpx.AsyncClient, base_url: str) -> None:
        self._http = http
        self._base = base_url.rstrip("/")

    async def get_result(self, job_id: str) -> dict[str, Any] | None:
        try:
            resp = await self._http.get(f"{self._base}/api/v1/ops/backtest/{job_id}/result")
        except httpx.HTTPError as e:
            raise UpstreamError("backtest-engine", repr(e)) from e
        if resp.status_code == 404:
            return None
        if resp.status_code == 409:
            raise EvidenceNotReadyError(_detail(resp))
        if resp.status_code != 200:
            raise UpstreamError("backtest-engine", _detail(resp))
        return dict(resp.json())

    async def family_runs(self, family: str) -> list[dict[str, Any]]:
        try:
            resp = await self._http.get(
                f"{self._base}/api/v1/ops/backtest/results", params={"limit": FAMILY_RUNS_LIMIT}
            )
        except httpx.HTTPError as e:
            raise UpstreamError("backtest-engine", repr(e)) from e
        if resp.status_code != 200:
            raise UpstreamError("backtest-engine", _detail(resp))
        runs = resp.json().get("runs", [])
        return [r for r in runs if r.get("strategy_family") == family]
