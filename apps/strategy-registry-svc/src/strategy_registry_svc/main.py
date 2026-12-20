"""Strategy Registry Service — Stores strategy definitions and lineage."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from platform_security import JWTSettings

from platform_config import get_nats
from platform_config.service import service_lifespan
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening
from strategy_registry_svc.config import StrategyRegistrySettings
from strategy_registry_svc.outbox import build_dispatcher
from strategy_registry_svc.routes import build_write_router, family_defaults_router, router

logger = get_logger(__name__)

SERVICE_NAME = "strategy-registry-svc"


async def _audit_bucket_caps_on_startup() -> None:
    """Startup-time bucket-cap audit.

    Sums active strategies per bucket and emits a structured WARNING for any
    bucket that already exceeds its cap, for example after allocations were
    edited directly in the database.

    Does NOT crash the service — the existing drift pre-dates enforcement and
    operators need the service running to apply the fix. The warning is loud
    enough that it will surface in log aggregation within one startup cycle.

    Also sets the Prometheus gauge initial values so dashboards are correct
    even before the first mutation.
    """
    from platform_config import get_session  # noqa: PLC0415
    from platform_observability.metrics import strategy_registry_bucket_utilisation_pct  # noqa: PLC0415
    from strategy_registry_svc.service import StrategyRegistryService  # noqa: PLC0415

    cap_c = float(os.environ.get("CAPITAL_ALLOCATION_BUCKET_CAP_CONSERVATIVE", "70.0"))
    cap_d = float(os.environ.get("CAPITAL_ALLOCATION_BUCKET_CAP_DYNAMIC", "30.0"))
    caps: dict[str, float] = {"conservative": cap_c, "dynamic": cap_d}

    try:
        async with get_session() as session:
            svc = StrategyRegistryService(session)
            utilisation = await svc.bucket_utilisation()

        for bucket, used_pct in utilisation.items():
            strategy_registry_bucket_utilisation_pct.labels(bucket=bucket).set(used_pct)
            cap = caps[bucket]
            if used_pct > cap:
                logger.warning(
                    "bucket_cap_over_at_startup",
                    bucket=bucket,
                    used_pct=used_pct,
                    cap_pct=cap,
                    over_pct=round(used_pct - cap, 2),
                    remediation=(
                        f"PATCH active strategies' max_allocation_pct down, or raise "
                        f"CAPITAL_ALLOCATION_BUCKET_CAP_{bucket.upper()} above {used_pct:.1f}"
                    ),
                )
            else:
                logger.info(
                    "bucket_cap_within_limit",
                    bucket=bucket,
                    used_pct=used_pct,
                    cap_pct=cap,
                    headroom_pct=round(cap - used_pct, 2),
                )
    except Exception:  # noqa: BLE001
        logger.warning(
            "bucket_cap_startup_audit_failed",
            exc_info=True,
            note="Audit is best-effort — service continues startup",
        )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Service startup and shutdown using the shared service lifecycle.

    The outbox dispatcher is started after NATS+DB are up and stopped
    before they come down, so every publish attempt sees a live bus
    and every session-scope enqueue sees a live session factory.
    """
    settings = StrategyRegistrySettings()
    async with service_lifespan(
        app,
        service_name=SERVICE_NAME,
        settings=settings,
        setup_db=True,
        setup_nats=True,
    ):
        # Seed family defaults — idempotent; operator overrides are preserved
        from platform_config import get_session
        from strategy_registry_svc.family_defaults_seed import upsert_all as upsert_family_defaults

        async with get_session() as session:
            touched = await upsert_family_defaults(session)
            logger.info("family_defaults_seeded", rows_touched=touched)

        # Startup-time bucket-cap audit — logs WARNING if any bucket is over cap,
        # and sets the Prometheus gauge initial values.
        await _audit_bucket_caps_on_startup()

        dispatcher = build_dispatcher(get_nats())
        await dispatcher.start()
        logger.info("strategy_registry_outbox_dispatcher_started")
        try:
            yield
        finally:
            await dispatcher.stop()
            logger.info("strategy_registry_outbox_dispatcher_stopped")


def create_app(settings: StrategyRegistrySettings | None = None) -> FastAPI:
    """Create the FastAPI application with standard hardening."""
    cfg = settings or StrategyRegistrySettings()

    app = FastAPI(
        title="Strategy Registry Service",
        version="0.1.0",
        lifespan=lifespan,
    )

    apply_standard_hardening(
        app,
        service_name=SERVICE_NAME,
        version="0.1.0",
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    app.include_router(router)
    app.include_router(build_write_router(jwt_settings=JWTSettings(), auth_required=cfg.auth_required))
    app.include_router(family_defaults_router)

    return app


app = create_app()
