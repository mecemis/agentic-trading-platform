"""FastAPI read API -- serves the narrative radar + token opportunities.

Read-only / advisory. A dashboard (or any client) consumes these endpoints:

* GET /health, /ready, /startup -> shared liveness/readiness (platform_observability)
* GET /narratives             -> narrative radar (ranked, by lifecycle stage)
* GET /narratives/{id}        -> one narrative's snapshot (404 if unknown)
* GET /narratives/{id}/tokens -> that narrative's member tokens, scored + tiered
* GET /opportunities          -> tokens ranked by score + grouped by risk tier
* GET /tokens/{id}            -> one token's scorecard (404 if unknown)
* GET /portfolios             -> three suggested portfolios (conservative/balanced/aggressive)
* GET /capital-flows          -> sector-rotation leaderboard + stablecoin-supply regime
* GET /ingest/status          -> whether the collection cycle runs, and when it last did

Serving model: the daily ingest cycle materializes the rendered views into a
``SnapshotStore``; these endpoints serve the latest snapshot directly (sub-second)
instead of recomputing scoring + membership from the observation store on every
request. When no snapshot exists yet (cold start) -- or no snapshot store is
wired (unit tests) -- they fall back to recomputing from the FeatureStore via the
same builders, so the JSON shape is identical either way.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, HTTPException

from narrative_svc.narrative.etf_flows import US_SPOT_ETF_IDS, etf_flow_signal
from narrative_svc.narrative.flows import narrative_flows
from narrative_svc.narrative.regime import macro_regime
from narrative_svc.narrative.tracker import NarrativeTracker
from narrative_svc.output import (
    build_capital_flows,
    build_narrative_radar,
    build_opportunities,
    build_portfolios_view,
)
from narrative_svc.output.opportunities import token_to_dict
from narrative_svc.portfolio import build_portfolios
from narrative_svc.scheduler import IngestScheduler, ingest_settings_from_env
from narrative_svc.scoring.membership import score_narrative_members
from narrative_svc.scoring.scorer import TokenScorer
from narrative_svc.store.base import FeatureStore
from narrative_svc.store.snapshots import SnapshotStore, make_postgres_backends
from platform_config import get_clock
from platform_observability.health import HealthRegistry, register_health_endpoints


def create_app(
    store: FeatureStore,
    snapshot_store: SnapshotStore | None = None,
    *,
    scheduler: IngestScheduler | None = None,
) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # The collection cycle runs beside the read API: without it the pages stay empty.
        task = asyncio.create_task(scheduler.run_forever()) if scheduler is not None and scheduler.enabled else None
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(
        title="narrative-svc", version="0.1.0", description="Narrative intelligence (read-only)", lifespan=lifespan
    )

    async def _snapshot(view_key: str) -> dict[str, Any] | None:
        """Latest materialized payload for ``view_key`` (None -> recompute)."""
        if snapshot_store is None:
            return None
        snap = await snapshot_store.latest(view_key)
        return snap.payload if snap is not None else None

    # Same /health contract as every other service, so the Service Health page
    # shows this one's version and uptime too.
    register_health_endpoints(app, HealthRegistry(service_name="narrative-svc", version=app.version))

    @app.get("/ingest/status")
    async def ingest_status() -> dict[str, Any]:
        if scheduler is not None:
            return await scheduler.status()
        last = await snapshot_store.latest("radar") if snapshot_store is not None else None
        return {
            "enabled": False,
            "interval_hours": None,
            "running": False,
            "last_collected_at": last.generated_at.isoformat() if last is not None else None,
            "last_error": None,
        }

    @app.get("/narratives")
    async def narratives() -> dict[str, Any]:
        cached = await _snapshot("radar")
        if cached is not None:
            return cached
        now = get_clock().now()
        return build_narrative_radar(await NarrativeTracker(store).snapshot(now), generated_at=now)

    @app.get("/narratives/{narrative_id}")
    async def narrative_detail(narrative_id: str) -> dict[str, Any]:
        radar = await _snapshot("radar")
        if radar is None:
            now = get_clock().now()
            radar = build_narrative_radar(await NarrativeTracker(store).snapshot(now), generated_at=now)
        for narrative in radar["narratives"]:
            if narrative["id"] == narrative_id:
                return narrative  # type: ignore[no-any-return]
        raise HTTPException(status_code=404, detail=f"narrative '{narrative_id}' not found")

    @app.get("/narratives/{narrative_id}/tokens")
    async def narrative_tokens(narrative_id: str) -> dict[str, Any]:
        cached = await _snapshot("narrative_tokens")
        if cached is not None and narrative_id in cached:
            return cached[narrative_id]  # type: ignore[no-any-return]
        now = get_clock().now()
        members = await score_narrative_members(store, narrative_id, now)
        return build_opportunities(members, generated_at=now)

    @app.get("/opportunities")
    async def opportunities() -> dict[str, Any]:
        cached = await _snapshot("opportunities")
        if cached is not None:
            return cached
        now = get_clock().now()
        return build_opportunities(await TokenScorer(store).score(now), generated_at=now)

    @app.get("/tokens/{token_id}")
    async def token_detail(token_id: str) -> dict[str, Any]:
        # A single-token score is cheap regardless of snapshot state -- no need to
        # rank the whole universe just to return one scorecard.
        now = get_clock().now()
        snap = await TokenScorer(store).score_one(token_id, now)
        if snap is None:
            raise HTTPException(status_code=404, detail=f"token '{token_id}' not found")
        return token_to_dict(snap)

    @app.get("/portfolios")
    async def portfolios() -> dict[str, Any]:
        cached = await _snapshot("portfolios")
        if cached is not None:
            return cached
        now = get_clock().now()
        return build_portfolios_view(build_portfolios(await TokenScorer(store).score(now), now), generated_at=now)

    @app.get("/capital-flows")
    async def capital_flows() -> dict[str, Any]:
        cached = await _snapshot("capital_flows")
        if cached is not None:
            return cached
        now = get_clock().now()
        flows = await narrative_flows(store, now)
        regime = await macro_regime(store, now)
        etf_flows = [await etf_flow_signal(store, now, etf_id=eid) for eid in US_SPOT_ETF_IDS]
        names = {s.narrative_id: s.name for s in await NarrativeTracker(store).snapshot(now)}
        return build_capital_flows(flows, regime, etf_flows=etf_flows, names=names, generated_at=now)

    return app


def build_app_from_env() -> FastAPI:
    """Build a Postgres-backed app from DATABASE_URL (or PLATFORM_DATABASE_URL).

    Run with:  uvicorn --factory narrative_svc.api:build_app_from_env
    (the engine lives for the process lifetime).
    """
    store, snapshot_store, _engine = make_postgres_backends(
        os.environ.get("DATABASE_URL") or os.environ["PLATFORM_DATABASE_URL"]
    )
    # Imported here: the cycle pulls in every source adapter, which the read routes never need.
    from narrative_svc.main import run_cycle

    settings = ingest_settings_from_env(os.environ)
    scheduler = IngestScheduler(
        snapshot_store,
        lambda: run_cycle(store, snapshot_store),
        interval=settings.interval,
        enabled=settings.enabled,
    )
    return create_app(store, snapshot_store, scheduler=scheduler)
