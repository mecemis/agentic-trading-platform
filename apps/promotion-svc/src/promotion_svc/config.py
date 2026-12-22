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
    # Durable candidate store (strategies.promotion_candidates). promotion-svc
    # alone records a strategy's stage, so this is on by default; set
    # ``PROMOTION_USE_POSTGRES_STORE=false`` only for a throwaway run without
    # Postgres. Tests pass their own store.
    use_postgres_store: bool = True

    # Where the evidence is read and the stage recorded.
    strategy_registry_url: str = "http://localhost:8012"
    backtest_engine_url: str = "http://localhost:8013"
    downstream_timeout_seconds: float = 10.0
