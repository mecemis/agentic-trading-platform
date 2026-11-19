"""Configuration for Notification Service."""

from platform_config.settings import PlatformSettings


class NotificationSettings(PlatformSettings):
    """Notification Service settings."""

    model_config = {"env_prefix": "NOTIFICATION_"}

    slack_webhook_url: str = ""
    slack_channel: str = "#trading-alerts"

    # Local JSONL journal of every Alertmanager webhook received. The
    # journal is the guaranteed delivery tier (Slack is best-effort on
    # top): greppable, survives restarts, and works with zero secrets.
    alerts_journal_path: str = "logs/alerts_journal.jsonl"

    # --- Hardening ---
    rate_limit_requests: int = 60
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True
