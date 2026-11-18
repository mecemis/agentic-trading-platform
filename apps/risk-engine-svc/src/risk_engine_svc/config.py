"""Configuration for Risk Engine Service.

All risk thresholds are defined here with conservative defaults.
The fail-closed philosophy means: when in doubt, use tighter limits.
Every threshold can be overridden via environment variables with the
RISK_ENGINE_ prefix.
"""

from __future__ import annotations

from pydantic import Field

from platform_config.settings import PlatformSettings


class RiskEngineSettings(PlatformSettings):
    """Risk Engine Service settings.

    Environment variable prefix: RISK_ENGINE_

    These thresholds define the safety envelope for all trading activity.
    Every value is intentionally conservative — operators must explicitly
    loosen limits for their risk appetite.
    """

    model_config = {"env_prefix": "RISK_ENGINE_"}

    # --- Timing ---
    timeout_ms: int = 500
    """Maximum time (ms) for a single risk evaluation. Fail-closed on timeout."""

    # --- Per-intent (Tier 1) thresholds ---
    max_position_pct: float = 10.0
    """Maximum single position size as a percentage of portfolio equity."""

    max_notional: float = 50_000.0
    """Maximum single trade notional value in USD."""

    max_daily_loss_pct: float = 5.0
    """Maximum daily loss as a percentage of starting equity. Triggers reject."""

    max_drawdown_pct: float = 15.0
    """Maximum portfolio drawdown from peak equity. Triggers reject."""

    max_concurrent_positions: int = 20
    """Maximum number of open positions across all strategies."""

    stale_data_threshold_s: int = 60
    """Maximum age (seconds) of data feeding a trade intent before rejection."""

    # --- Portfolio-level (Tier 2) thresholds ---
    max_gross_exposure_pct: float = 200.0
    """Maximum gross exposure as a percentage of equity. Paper can exceed 100%."""

    max_net_exposure_pct: float = 100.0
    """Maximum net exposure as a percentage of equity."""

    # --- Global controls ---
    global_risk_multiplier: float = 1.0
    """Multiplier applied to all thresholds. <1.0 tightens, >1.0 loosens."""

    # --- Infrastructure ---
    redis_url: str = "redis://localhost:6379/0"
    redis_state_ttl_s: int = 300
    """TTL for cached risk state in Redis (seconds)."""

    redis_fallback_enabled: bool = True
    """Whether to fall back to PostgreSQL when Redis is unavailable."""

    nats_audit_subject: str = "risk.audit"
    """NATS subject for publishing risk audit events."""

    # --- Service hardening ---
    rate_limit_requests: int = 120
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True

    # Phase 4 of order-management architecture: dynamic leverage caps.
    # Reject intents whose requested leverage exceeds the per-symbol cap.
    # max_per_symbol_leverage is a per-symbol override dict; missing
    # symbols fall back to max_per_symbol_leverage_default.
    max_per_symbol_leverage_default: float = 20.0
    max_per_symbol_leverage: dict[str, float] = Field(default_factory=dict)
    # Portfolio-aggregate leverage cap. Reject when (current_gross_exposure +
    # new_notional × leverage) / equity > this.
    max_portfolio_aggregate_leverage: float = 10.0
    # Drawdown-conditional auto-deleveraging: when current_drawdown_pct exceeds
    # the conditional threshold, force a tighter per-intent leverage cap.
    drawdown_conditional_cap_pct: float = 15.0
    drawdown_conditional_max_leverage: float = 3.0

    # --- DrawdownTracker ---
    portfolio_state_url: str = "http://localhost:8017"
    """Base URL of portfolio-state-svc. Used by DrawdownTracker to poll equity."""
    drawdown_poll_interval_s: float = 30.0
    """How often (seconds) DrawdownTracker polls portfolio-state-svc for equity."""
