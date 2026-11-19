"""Configuration for Paper Execution Service."""

from typing import Literal

from platform_config.settings import PlatformSettings
from platform_models import LEGACY_CRYPTO_VENUE


class PaperExecutionSettings(PlatformSettings):
    """Paper Execution Service settings."""

    model_config = {"env_prefix": "PAPER_EXECUTION_"}

    # Multi-venue V3. Venue attributed to an intent that names none
    # (pre-schema-1.2 events). Equity-shaped symbols resolve to the equity venue
    # regardless. Paper reaches no exchange, but keying the paper book the same
    # way as the live book is what keeps the two comparable.
    default_venue: str = LEGACY_CRYPTO_VENUE

    slippage_bps: float = 5.0
    fee_rate_bps: float = 10.0
    fill_probability: float = 0.95
    simulated_latency_ms: int = 50

    # Hardening
    rate_limit_requests: int = 60
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True

    # Idempotency TTL for intent-based dedupe. An intent replayed within
    # this window will be dropped — outside it, we assume the upstream
    # actually intends to re-issue the trade.
    intent_idempotency_ttl_seconds: float = 3600.0
    # Backend for the intent-idempotency fast-path. ``redis`` is the
    # production default — reservations survive process restart. See
    # live-execution-svc for the full rationale.
    intent_idempotency_backend: Literal["redis", "memory"] = "redis"
    intent_idempotency_fail_open: bool = True

    # Max acceptable age for an inbound intent before we refuse to
    # execute. Stale intents are a protocol smell — something was
    # queued or replayed and no longer reflects live market conditions.
    intent_max_age_seconds: float = 60.0

    # Fallback to a non-durable in-memory store if the PostgreSQL
    # backend is unreachable at startup. MUST be False in any
    # environment that runs long-lived paper validation, because
    # fills, positions, and balances would be lost on a restart. The
    # flag exists solely for local development where Postgres is not
    # available. When True AND the DB health check fails, the service
    # logs a LOUD ERROR-level warning and continues with in-memory
    # state.
    enable_in_memory_fallback: bool = False

    # Funding-payment settler poll interval. The settler scans
    # ``market_data.funding_rates`` for new events and credits the
    # corresponding cash flow to open paper positions. Polling every
    # 60s is well below the 8h funding cadence, so the worst-case lag
    # between a funding event landing in the DB and being credited is
    # one tick. Set higher in noisy environments to reduce DB load.
    funding_settler_poll_interval_s: float = 60.0
