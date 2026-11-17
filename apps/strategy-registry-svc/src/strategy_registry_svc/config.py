"""Configuration for Strategy Registry Service."""

from platform_config.settings import PlatformSettings


class StrategyRegistrySettings(PlatformSettings):
    """Strategy Registry Service settings."""

    model_config = {"env_prefix": "STRATEGY_REGISTRY_"}

    max_strategies: int = 100

    # --- Hardening ---
    rate_limit_requests: int = 60
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True
