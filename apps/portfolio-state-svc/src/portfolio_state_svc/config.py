"""Configuration for Portfolio State Service."""

from pydantic import AliasChoices, Field

from platform_config.settings import PlatformSettings
from platform_models import LEGACY_CRYPTO_VENUE


class PortfolioStateSettings(PlatformSettings):
    """Portfolio State Service settings."""

    model_config = {"env_prefix": "PORTFOLIO_STATE_", "populate_by_name": True}

    snapshot_interval_s: int = 30
    analytics_cache_ttl_s: int = 30

    # Multi-venue V3. Venue attributed to a position event that names none
    # (pre-schema-1.3 events, in flight across a rolling restart). Equity-shaped
    # symbols resolve to the equity venue regardless. Defaults to the venue the
    # platform executed everything on before venues existed, which is what those
    # events implicitly meant.
    default_venue: str = LEGACY_CRYPTO_VENUE

    # --- Hardening ---
    rate_limit_requests: int = 60
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True

    # Watchdog (Phase 6 follow-on — alert-only MVP)
    watchdog_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_ENABLED",
            "PORTFOLIO_STATE_WATCHDOG_ENABLED",
            "watchdog_enabled",
        ),
    )
    watchdog_interval_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_INTERVAL_SECONDS",
            "PORTFOLIO_STATE_WATCHDOG_INTERVAL_SECONDS",
            "watchdog_interval_seconds",
        ),
    )
    watchdog_max_position_age_hours: int = Field(
        default=168,  # 7 days
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_MAX_POSITION_AGE_HOURS",
            "PORTFOLIO_STATE_WATCHDOG_MAX_POSITION_AGE_HOURS",
            "watchdog_max_position_age_hours",
        ),
    )
    watchdog_max_drawdown_pct: float = Field(
        default=15.0,
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_MAX_DRAWDOWN_PCT",
            "PORTFOLIO_STATE_WATCHDOG_MAX_DRAWDOWN_PCT",
            "watchdog_max_drawdown_pct",
        ),
    )
    watchdog_degraded_lookback_hours: int = Field(
        default=24,
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_DEGRADED_LOOKBACK_HOURS",
            "PORTFOLIO_STATE_WATCHDOG_DEGRADED_LOOKBACK_HOURS",
            "watchdog_degraded_lookback_hours",
        ),
    )
    # Rule D — cumulative_loss. Catches "death by 1000 cuts" patterns
    # where a strategy churns through many small round-trips, each
    # individually under the per-position drawdown threshold (Rule B)
    # but whose sum bleeds material capital. Surfaced 2026-05-02 by
    # mean-rev-eth-v1: 437 orders in 7 days, cumulative realized PnL
    # -$7,651, but no single watchdog rule fired because each round-
    # trip was small and no eval row was flagged is_degraded=true.
    #
    # Default $1,000 == 1% of the default $100k paper starting balance.
    # Operator should size to risk appetite. 0 disables the rule.
    watchdog_max_cumulative_loss_usd: float = Field(
        default=1000.0,
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_MAX_CUMULATIVE_LOSS_USD",
            "PORTFOLIO_STATE_WATCHDOG_MAX_CUMULATIVE_LOSS_USD",
            "watchdog_max_cumulative_loss_usd",
        ),
    )

    # Watchdog auto-close (PR-B — operator opt-in only, OFF by default)
    watchdog_auto_close_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_AUTO_CLOSE_ENABLED",
            "PORTFOLIO_STATE_WATCHDOG_AUTO_CLOSE_ENABLED",
            "watchdog_auto_close_enabled",
        ),
    )
    # Phase B Day 4 — barrier_breach detection. Default ON because the
    # position OPENED with explicit SL/TP/time barriers; respecting them
    # is correct strategy behaviour, not a defensive safety override.
    # Set False to silence the rule for debugging without disabling the
    # other watchdog rules. Independent of watchdog_auto_close_enabled
    # (this gates DETECTION; that gates the close action).
    watchdog_barrier_enforcement_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_BARRIER_ENFORCEMENT_ENABLED",
            "PORTFOLIO_STATE_WATCHDOG_BARRIER_ENFORCEMENT_ENABLED",
            "watchdog_barrier_enforcement_enabled",
        ),
    )
    # Rule F — trailing_stop_breach detection. Symmetric to the barrier flag
    # above: gates DETECTION only, so the rule can be silenced for debugging
    # without touching the other five.
    watchdog_trailing_enforcement_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_TRAILING_ENFORCEMENT_ENABLED",
            "PORTFOLIO_STATE_WATCHDOG_TRAILING_ENFORCEMENT_ENABLED",
            "watchdog_trailing_enforcement_enabled",
        ),
    )
    # Protective-exit auto-close. Narrower than watchdog_auto_close_enabled:
    # it closes ONLY on the two rules that enforce an exit the position was
    # deliberately opened with — barrier_breach (SL/TP/time) and
    # trailing_stop_breach. The other four rules (stale_position,
    # drawdown_breach, degraded_strategy, cumulative_loss) are defensive
    # overrides on a strategy's own judgement and stay alert-only unless the
    # blanket flag is on.
    #
    # The distinction matters because the blanket flag is an all-or-nothing
    # switch: turning it on to honour a stop-loss also flattens every position
    # older than watchdog_max_position_age_hours, profitable ones included.
    # An operator who sets a stop on a manual order is asking for the first
    # behaviour and not the second.
    watchdog_protective_close_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_PROTECTIVE_CLOSE_ENABLED",
            "PORTFOLIO_STATE_WATCHDOG_PROTECTIVE_CLOSE_ENABLED",
            "watchdog_protective_close_enabled",
        ),
    )
    # Which environments a close may be published for. Violations elsewhere are
    # still detected and alerted. Drop an environment whose execution service is
    # not running (e.g. "live" in flow-trader exclusive mode): a close published
    # there is never consumed and piles up on the durable JetStream consumer.
    watchdog_close_environments: list[str] = Field(
        default_factory=lambda: ["paper", "live"],
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_CLOSE_ENVIRONMENTS",
            "PORTFOLIO_STATE_WATCHDOG_CLOSE_ENVIRONMENTS",
            "watchdog_close_environments",
        ),
    )
    # Minimum seconds between two published closes for the same position. A
    # close is in flight until the position update arrives; re-sending it every
    # tick only duplicates it. 0 restores the publish-every-tick behaviour.
    watchdog_close_cooldown_seconds: int = Field(
        default=300,
        ge=0,
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_CLOSE_COOLDOWN_SECONDS",
            "PORTFOLIO_STATE_WATCHDOG_CLOSE_COOLDOWN_SECONDS",
            "watchdog_close_cooldown_seconds",
        ),
    )
    watchdog_risk_engine_url: str = Field(
        default="http://localhost:8006",
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_RISK_ENGINE_URL",
            "PORTFOLIO_STATE_WATCHDOG_RISK_ENGINE_URL",
            "watchdog_risk_engine_url",
        ),
    )
    watchdog_risk_engine_timeout_seconds: float = Field(
        default=2.0,
        validation_alias=AliasChoices(
            "PORTFOLIO_WATCHDOG_RISK_ENGINE_TIMEOUT_SECONDS",
            "PORTFOLIO_STATE_WATCHDOG_RISK_ENGINE_TIMEOUT_SECONDS",
            "watchdog_risk_engine_timeout_seconds",
        ),
    )
