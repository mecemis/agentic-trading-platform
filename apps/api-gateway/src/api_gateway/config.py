"""Configuration for API Gateway."""

from pydantic import Field

from platform_config.settings import PlatformSettings


class ApiGatewaySettings(PlatformSettings):
    """API Gateway settings."""

    model_config = {"env_prefix": "API_GATEWAY_"}

    cors_origins: list[str] = ["http://localhost:3000"]
    ws_throttle_ms: int = 100
    # Rate limits (per-process, per-subject).
    rate_limit_requests: int = 120
    rate_limit_window_seconds: float = 60.0
    # The gateway does not authenticate its callers, so the operator it acts for is
    # configuration: admin actions and their audit events are attributed to this name.
    operator_name: str = Field(default="operator", min_length=1)
