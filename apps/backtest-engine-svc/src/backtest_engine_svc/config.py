"""Configuration for Backtest Engine Service."""

from platform_config.settings import PlatformSettings


class BacktestEngineSettings(PlatformSettings):
    """Backtest Engine Service settings."""

    model_config = {"env_prefix": "BACKTEST_ENGINE_"}

    max_concurrent_backtests: int = 3
    backtest_timeout_minutes: int = 60

    # --- Operator backtest jobs (feature-flagged; default OFF in prod) ---
    # When enabled, the in-process dispatcher runs queued rows from
    # backtest.backtest_jobs and the ops command API is mounted. Read-only on
    # the registry + market_data; writes only to the isolated backtest.* schema.
    ops_backtest_enabled: bool = False
    ops_max_concurrent_backtests: int = 4
    ops_max_backtest_range_days: int = 3650
    ops_backtest_poll_interval_s: float = 2.0
    ops_backtest_lease_seconds: float = 300.0
    strategy_registry_url: str = "http://localhost:8012"

    # Hardening
    rate_limit_requests: int = 30
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True
