"""Configuration for Audit Service."""

from platform_config.settings import PlatformSettings


class AuditSettings(PlatformSettings):
    """Audit Service settings."""

    model_config = {"env_prefix": "AUDIT_"}

    batch_size: int = 100
    flush_interval_s: int = 5

    # --- Hardening ---
    rate_limit_requests: int = 60
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True
