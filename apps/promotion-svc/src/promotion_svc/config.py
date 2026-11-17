"""Configuration for Promotion Service."""

from platform_config.settings import PlatformSettings


class PromotionSettings(PlatformSettings):
    """Promotion Service settings."""

    model_config = {"env_prefix": "PROMOTION_"}

    stage_expiration_days_proposed: int = 30
    stage_expiration_days_sandbox: int = 90
    max_live_strategies: int = 10
    max_live_per_family: int = 3
    max_live_per_asset: int = 5

    # Hardening
    rate_limit_requests: int = 60
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True

    # Persistence
    # Durable candidate store. Default is False so local-dev and unit
    # tests can run without Postgres; production deployments flip this
    # to True (env: ``PROMOTION_USE_POSTGRES_STORE=true``). When True
    # the service performs ``init_db`` + ``close_db`` in the lifespan.
    use_postgres_store: bool = False
