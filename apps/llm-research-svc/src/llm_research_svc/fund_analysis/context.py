"""Context for the fund analyses: the measured view plus what was announced.

Recomputes nothing. The radar row, the detail payload and the announcement feed
all come from market-data-svc over HTTP — the same payloads the dashboard
renders — so the narrative and the table the operator is looking at cannot
disagree about the same number at the same instant.

Announcements are gathered best-effort, like headlines elsewhere. A read that
cites an SPK decision the price series does not show is the interesting case; a
feed outage must degrade the prompt, never fail the request.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from platform_observability import get_logger

logger = get_logger(__name__)

_TIMEOUT_S = 30.0

#: Categories carry up to several hundred funds; the rotation read needs the
#: aggregate, not every member, so members are summarised before the prompt.
_ROTATION_SAMPLE = 8


class FundContextError(RuntimeError):
    """The measured view is unavailable (maps to HTTP 503/404)."""


@dataclass(frozen=True)
class FundOutlookContext:
    """One fund's measured detail, plus the announcements naming it."""

    fund: dict[str, Any]
    window: str
    peer_members: int
    cash_rate_pct: float | None
    benchmarks: tuple[dict[str, Any], ...]
    monthly_flows: tuple[dict[str, Any], ...]
    splits: tuple[dict[str, Any], ...]
    disclosures: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    #: Where inflation, the deposit rate and the markets are heading. Every
    #: horizon view reasons from this rather than from the fund's own record.
    macro: dict[str, Any] = field(default_factory=dict)
    #: Index levels at the window's end, so the prompt can state the three paths
    #: as one comparison instead of shipping 251 points.
    end_index: dict[str, float | None] = field(default_factory=dict)


@dataclass(frozen=True)
class CategoryRotationContext:
    """Every category, aggregated, with where its money went."""

    as_of: str
    categories: tuple[dict[str, Any], ...]
    benchmarks: tuple[dict[str, Any], ...]
    fund_count: int
    measured_count: int
    disclosures: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    macro: dict[str, Any] = field(default_factory=dict)


def _num(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def summarise_categories(funds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate the radar into one row per category.

    Medians rather than means throughout: fund returns in this market have a fat
    right tail — one free fund in the set returned 668% over a year — and a mean
    would report the tail as the typical experience.
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in funds:
        category = row.get("kategori")
        if category:
            grouped.setdefault(str(category), []).append(row)

    def median(values: list[float]) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        middle = len(ordered) // 2
        if len(ordered) % 2:
            return ordered[middle]
        return (ordered[middle - 1] + ordered[middle]) / 2.0

    out: list[dict[str, Any]] = []
    for category, rows in grouped.items():
        real = [v for v in (_num(r.get("reel_getiri_1y")) for r in rows) if v is not None]
        # Short-horizon figures, without which a 1-3 month call has nothing to
        # stand on. The first rotation read returned "insufficient" for every
        # tactical stance — correctly, because only twelve-month medians were
        # supplied — which left half the schema dead weight.
        real_1m = [v for v in (_num(r.get("reel_getiri_1a")) for r in rows) if v is not None]
        nominal_1m = [v for v in (_num(r.get("getiri_1a")) for r in rows) if v is not None]
        nominal_3m = [v for v in (_num(r.get("getiri_3a")) for r in rows) if v is not None]
        deposit = [v for v in (_num(r.get("mevduat_farki_1y")) for r in rows) if v is not None]
        flows = [v for v in (_num(r.get("net_akis_1a")) for r in rows) if v is not None]
        size = [v for v in (_num(r.get("portfoy_buyukluk")) for r in rows) if v is not None]
        vol = [v for v in (_num(r.get("vol_1y_pct")) for r in rows) if v is not None]
        # The disagreement this lane exists to surface, counted per category.
        rising_but_losing = sum(1 for r in rows if r.get("trend") == "yukari" and r.get("trend_nakit") == "asagi")
        out.append(
            {
                "kategori": category,
                "funds": len(rows),
                "measured": sum(1 for r in rows if r.get("trend") is not None),
                "median_real_return_1m": median(real_1m),
                "median_return_1m": median(nominal_1m),
                "median_return_3m": median(nominal_3m),
                "median_real_return_1y": median(real),
                "median_vs_deposit_1y": median(deposit),
                "median_vol_1y": median(vol),
                "total_size": sum(size) if size else None,
                "total_net_flow_1m": sum(flows) if flows else None,
                "funds_beating_deposit": sum(1 for v in deposit if v > 0),
                "funds_with_deposit_figure": len(deposit),
                "rising_but_losing_to_cash": rising_but_losing,
                "largest": [
                    {
                        "fon_kodu": r.get("fon_kodu"),
                        "size": _num(r.get("portfoy_buyukluk")),
                        "vs_deposit_1y": _num(r.get("mevduat_farki_1y")),
                    }
                    for r in sorted(rows, key=lambda x: _num(x.get("portfoy_buyukluk")) or 0.0, reverse=True)[
                        :_ROTATION_SAMPLE
                    ]
                ],
            }
        )
    return sorted(out, key=lambda c: c.get("total_size") or 0.0, reverse=True)


class FundContextBuilder:
    """Fetches the measured views and the announcements that go with them."""

    def __init__(self, *, market_data_url: str) -> None:
        self._market_data_url = market_data_url.rstrip("/")

    async def _get(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        url = f"{self._market_data_url}{path}"
        # None params are dropped rather than forwarded: httpx serialises them
        # as an empty string, which downstream binds as a real value.
        query = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
                response = await client.get(url, params=query or None)
        except httpx.HTTPError as exc:
            raise FundContextError(f"market-data-svc unreachable: {exc}") from exc
        if response.status_code == 404:
            raise FundContextError("no such fund")
        if response.status_code == 503:
            raise FundContextError("the fund view has not been built yet — the TEFAS cycle has not completed")
        if response.status_code >= 400:
            raise FundContextError(f"fund view failed: {response.status_code}")
        return response.json()

    async def _macro(self) -> dict[str, Any]:
        """The macro path. Absent is survivable; a wrong one is not, so a
        failure degrades the prompt rather than inventing a trajectory."""
        try:
            payload = await self._get("/api/v1/funds/macro")
        except FundContextError as exc:
            logger.warning("fund_macro_fetch_failed", error=str(exc))
            return {}
        return payload if isinstance(payload, dict) else {}

    async def _disclosures(self, limit: int = 25) -> tuple[dict[str, Any], ...]:
        try:
            payload = await self._get("/api/v1/funds/disclosures", params={"limit": limit})
        except FundContextError as exc:
            logger.warning("fund_disclosures_fetch_failed", error=str(exc))
            return ()
        return tuple((payload or {}).get("disclosures") or ())

    async def build_outlook(self, fon_kodu: str, *, window: str = "1y") -> FundOutlookContext:
        payload = await self._get(f"/api/v1/funds/{fon_kodu}", params={"window": window})
        if not isinstance(payload, dict) or not payload.get("fund"):
            raise FundContextError("unexpected fund payload")
        series = payload.get("series") or []
        last = series[-1] if series else {}
        return FundOutlookContext(
            fund=payload["fund"],
            window=str(payload.get("window") or window),
            peer_members=int(payload.get("peer_members") or 0),
            cash_rate_pct=_num(payload.get("cash_rate_pct")),
            benchmarks=tuple(payload.get("benchmarks") or ()),
            monthly_flows=tuple(payload.get("monthly_flows") or ()),
            splits=tuple(payload.get("splits") or ()),
            disclosures=tuple(payload.get("disclosures") or ()),
            macro=await self._macro(),
            end_index={
                "fund": _num(last.get("endeks")),
                "peers": _num(last.get("akran_endeks")),
                "cash": _num(last.get("nakit_endeks")),
            },
        )

    async def build_forecast_board(
        self, *, limit: int = 40, min_size_try: float = 100_000_000.0
    ) -> tuple[CategoryRotationContext, list[dict[str, Any]]]:
        """The rotation view plus the funds a forward call may be made on.

        The eligible set is filtered by size and by whether the fund has been
        measured at all, not by how well it has done. Screening candidates on
        past return would rebuild the ranking the persistence research killed,
        inside the feature that was built to avoid it.
        """
        radar = await self._get("/api/v1/funds/radar", params={"limit": 5000})
        if not isinstance(radar, dict):
            raise FundContextError("unexpected radar payload")
        funds = list(radar.get("funds") or [])
        eligible = [
            f
            for f in funds
            if _num(f.get("portfoy_buyukluk")) is not None
            and (_num(f.get("portfoy_buyukluk")) or 0.0) >= min_size_try
            and f.get("trend") is not None
        ]
        # Largest first. Size is not a quality signal — it is a liquidity and
        # data-quality one: a fund holding a hundred million lira has a series
        # worth reasoning about and can absorb an order.
        eligible.sort(key=lambda f: _num(f.get("portfoy_buyukluk")) or 0.0, reverse=True)
        context = await self._rotation_from(radar, funds)
        return context, eligible[:limit]

    async def log_forecast(self, payload: dict[str, Any], *, backend: str, model: str, prompt_version: str) -> int:
        """Hand the calls to market-data-svc to be stored and scored later.

        Best-effort: a logging failure must not lose the analysis the operator
        is waiting for. It does cost the scoreboard a row, so it is logged loudly
        rather than swallowed.
        """
        url = f"{self._market_data_url}/api/v1/funds/forecasts"
        body = {"analysis": payload, "backend": backend, "model": model, "prompt_version": prompt_version}
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
                response = await client.post(url, json=body)
            if response.status_code >= 400:
                logger.warning("fund_forecast_log_rejected", status=response.status_code, body=response.text[:200])
                return 0
            return int((response.json() or {}).get("logged") or 0)
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("fund_forecast_log_failed", error=str(exc))
            return 0

    async def log_outlook(
        self, payload: dict[str, Any], *, fon_kodu: str, backend: str, model: str, prompt_version: str
    ) -> dict[str, Any]:
        """Hand one fund read's horizon views to market-data-svc to be scored.

        Best-effort, like the board forecast's logging: the operator is waiting
        for the read, and a logging failure must not cost them the analysis. It
        does cost the scoreboard a row, so it is logged loudly.
        """
        url = f"{self._market_data_url}/api/v1/funds/forecasts/outlook"
        body = {
            "fon_kodu": fon_kodu,
            "analysis": payload,
            "backend": backend,
            "model": model,
            "prompt_version": prompt_version,
        }
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
                response = await client.post(url, json=body)
            if response.status_code >= 400:
                logger.warning("fund_outlook_log_rejected", status=response.status_code, body=response.text[:200])
                return {"logged": 0}
            result = response.json() or {}
            return result if isinstance(result, dict) else {"logged": 0}
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("fund_outlook_log_failed", error=str(exc))
            return {"logged": 0}

    async def _rotation_from(self, radar: dict[str, Any], funds: list[dict[str, Any]]) -> CategoryRotationContext:
        benchmarks = await self._get("/api/v1/funds/benchmarks")
        as_of = ""
        for row in funds:
            if row.get("son_seans"):
                as_of = str(row["son_seans"])
                break
        return CategoryRotationContext(
            as_of=as_of,
            categories=tuple(summarise_categories(funds)),
            benchmarks=tuple((benchmarks or {}).get("benchmarks") or ()),
            fund_count=int(radar.get("count") or 0),
            measured_count=int(radar.get("measured") or 0),
            disclosures=await self._disclosures(),
            macro=await self._macro(),
        )

    async def build_rotation(self) -> CategoryRotationContext:
        radar = await self._get("/api/v1/funds/radar", params={"limit": 5000})
        if not isinstance(radar, dict):
            raise FundContextError("unexpected radar payload")
        return await self._rotation_from(radar, list(radar.get("funds") or []))
