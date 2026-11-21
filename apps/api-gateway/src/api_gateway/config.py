"""Configuration for API Gateway."""

from platform_config.settings import PlatformSettings


class ApiGatewaySettings(PlatformSettings):
    """API Gateway settings."""

    model_config = {"env_prefix": "API_GATEWAY_"}

    cors_origins: list[str] = ["http://localhost:3000"]
    ws_throttle_ms: int = 100
    # Rate limits (per-process, per-subject).
    rate_limit_requests: int = 120
    rate_limit_window_seconds: float = 60.0
    # Require auth for admin and query routes? Disable only in local dev.
    auth_required: bool = True
