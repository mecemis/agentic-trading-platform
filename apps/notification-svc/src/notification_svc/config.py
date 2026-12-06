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

    # --- NATS event notifications ---
    # Kill-switch, promotion and admin events from the bus. Off means the
    # service is a pure Alertmanager receiver and never touches NATS.
    events_enabled: bool = True
    # Same guarantee as the alerts journal, kept separate so each file has
    # one record shape.
    events_journal_path: str = "logs/events_journal.jsonl"
    # NATS is connected in the background with exponential backoff, so the
    # webhook stays up while the broker is down.
    nats_retry_initial_s: float = 1.0
    nats_retry_max_s: float = 30.0
    # Event ids remembered to drop JetStream redeliveries of events that
    # were already journaled.
    dedup_window_size: int = 1024

    # --- Hardening ---
    rate_limit_requests: int = 60
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True
