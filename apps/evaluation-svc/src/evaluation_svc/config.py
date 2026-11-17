"""Configuration for Evaluation Service."""

from platform_config.settings import PlatformSettings


class EvaluationSettings(PlatformSettings):
    """Evaluation Service settings."""

    model_config = {"env_prefix": "EVALUATION_"}

    rolling_window_days: int = 30
    min_trades_for_eval: int = 30

    # Hardening
    rate_limit_requests: int = 60
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True

    # Phase 8.1 (B8) — Drawdown-conditional strategy pause.
    # When enabled, evaluate_trades runs a 24h cumulative-PnL detector that
    # flags strategies losing > daily_drawdown_threshold_pct of allocated
    # capital in the window as is_degraded=true. SDA's existing degraded-
    # strategy gate then auto-skips emission until the next eval cycle
    # shows the strategy is no longer bleeding.
    daily_drawdown_pause_enabled: bool = True
    daily_drawdown_pause_threshold_pct: float = -5.0
    daily_drawdown_pause_min_trades: int = 3
    daily_drawdown_pause_window_hours: int = 24
