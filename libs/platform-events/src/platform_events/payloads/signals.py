"""Signal pipeline event payloads."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

#: Shared across the whole intent chain (created → sized → approved/rejected),
#: which is the point: a venue that is dropped at any hop is a venue the
#: execution service cannot honour.
_VENUE_DESCRIPTION = (
    "Execution venue this intent is for — a canonical id from "
    "``platform_models.venue`` (e.g. 'binance-global-perp', 'binance-tr-spot'). "
    "Exchange family + market; network (testnet/mainnet) is deliberately NOT "
    "part of it. ``None`` means unspecified, which execution treats as "
    "'whatever venue I serve' for backward compatibility with intents emitted "
    "before schema 1.2 — an explicit venue that does not match the serving "
    "venue is rejected fail-closed. Forwarded unchanged at every hop."
)


class FeaturesComputedPayload(BaseModel):
    """Emitted when the feature pipeline finishes computing indicators.

    **Point-in-time contract:** consumers MUST treat ``valid_from_ts`` as
    the latest market-data timestamp that was permitted to influence any
    value in ``features``. Any downstream use of a feature at bar T MUST
    verify ``payload.valid_from_ts <= T.close_ts``; otherwise a look-ahead
    bias violation has occurred and the consumer MUST reject the feature
    snapshot and route it to the DLQ.

    By default, feature-engine emits with ``valid_from_ts == candle_close_time``
    (the feature only saw data up to and including the closed bar).
    """

    model_config = {"frozen": True}

    symbol: str
    interval: str
    features: dict[str, float] = Field(
        description="Feature name to value mapping.",
    )
    feature_version: str = Field(
        description="Version of the feature pipeline that produced these.",
    )
    candle_close_time: datetime
    computed_at: datetime
    valid_from_ts: datetime = Field(
        description=(
            "Latest market-data timestamp allowed to influence this feature "
            "snapshot. Downstream consumers MUST enforce "
            "valid_from_ts <= current_bar.close_ts to prevent look-ahead bias."
        ),
    )


class RegimeDetectedPayload(BaseModel):
    """Emitted when the regime detection model classifies the current state."""

    model_config = {"frozen": True}

    symbol: str
    regime: str = Field(description="Detected regime label.")
    confidence: float = Field(ge=0.0, le=1.0)
    previous_regime: str | None = None
    model_version: str = ""
    detected_at: datetime
    # R26 (2026-05-10): bull-state probability from the parallel HMM
    # classifier, mapped via the fitted ``bull_state_index`` so the
    # value is always "P(market is in bull state)" regardless of which
    # internal HMM state is bull. ``None`` when the HMM has not been
    # calibrated for this symbol yet, or for non-1h regime events
    # (the HMM only runs on 1h closes — see hmm_classifier.py docstring).
    #
    # Strategy-decision-agent uses this as an OPTIONAL confidence
    # multiplier (see ``hmm_confidence_scale_enabled`` flag, default
    # off). Adding it to the canonical envelope rather than a separate
    # subject avoids the dual-subscribe-and-join complexity that the
    # alternative shadow-only design would require.
    hmm_bull_prob: float | None = Field(default=None, ge=0.0, le=1.0)
    # Phase 5.2 (order-management follow-on, 2026-05-18). Volatility regime
    # classification from realized ATR-pct: 'calm' | 'normal' | 'volatile' | 'extreme'.
    # Used by strategy-decision-agent's leverage_calculator to scale per-intent
    # leverage (calm = 1.5x mod, extreme = 0.5x mod). None when the rolling
    # window hasn't accumulated enough samples yet.
    vol_regime: str | None = Field(default=None)


class SignalIntentCreatedPayload(BaseModel):
    """A strategy agent proposes a trade intent."""

    model_config = {"frozen": True}

    intent_id: str
    symbol: str
    direction: str = Field(description="long | short | close_long | close_short")
    urgency: str = Field(description="immediate | limit_patient | conditional")
    time_horizon: str = Field(description="scalp | intraday | swing")
    strategy_id: str
    strategy_version: str
    agent_id: str
    confidence: float = Field(ge=0.0, le=1.0)
    entry_price: Decimal | None = None
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    max_notional: Decimal | None = None
    # Triple-barrier exit state for strategies parameterised with
    # ``exit_method='triple_barrier'`` (e.g. breakout-sol-v2,
    # momentum-btc-v2). Captures the SL/TP/time-barrier at intent
    # emission so portfolio-state-svc can persist them on position
    # open and the watchdog can fire ``barrier_breach`` violations
    # when SL hits, TP hits, or max-holding bars are exceeded.
    #
    # ``None`` for strategies without triple-barrier exits (most
    # funding_arb, mean_rev, tsmom, etc.) — backward compatible: the
    # Day-4 watchdog rule explicitly skips ``None`` payloads.
    #
    # Schema:
    #   {
    #     "stop_loss": str(decimal) | None,
    #     "take_profit": str(decimal) | None,
    #     "max_holding_bars": int | None,
    #     "bar_interval_seconds": int | None,
    #   }
    # ``opened_at_iso`` is appended by portfolio-state-svc on insert.
    barrier_state: dict[str, Any] | None = None
    trail_atr_mult: float | None = Field(
        default=None,
        description=(
            "ATR multiplier for the trailing stop (e.g., 2.0 = trail 2 ATRs behind HWM). "
            "None when exit_method doesn't use trailing. Forwarded unchanged through "
            "sized/approved envelopes; persisted on PositionUpdatedPayload at fill so "
            "portfolio-state-svc can initialize trailing_stop_state on open. "
            "See order-management spec §2."
        ),
    )
    atr_at_entry: Decimal | None = Field(
        default=None,
        description=(
            "Snapshot of ATR at the bar of intent emission (typically computed by "
            "strategy-decision-agent as ~2.5% of entry_price as a retail-cap "
            "approximation). Used by portfolio-state-svc to compute the initial "
            "trail price. None when exit_method doesn't use trailing."
        ),
    )
    trail_distance_bps: int | None = Field(
        default=None,
        gt=0,
        le=10_000,
        description=(
            "Trailing-stop distance in basis points of the high-water mark, as an "
            "ALTERNATIVE to the ATR pair above: 200 = trail 2% behind the HWM. "
            "Unlike trail_atr_mult the distance is proportional, so it widens as "
            "the position runs instead of silently tightening. Set by the operator's "
            "manual chart orders, which have no ATR to trail against; strategies "
            "keep using trail_atr_mult. When both are set, bps wins. "
            "See order-management spec §2."
        ),
    )
    leverage: float | None = Field(
        default=None,
        ge=0.1,
        le=20.0,
        description=(
            "Per-position leverage requested by strategy-decision-agent. "
            "None = use exchange default. Computed by leverage_calculator in "
            "Phase 4 of the order-management architecture."
        ),
    )
    exit_method: str | None = Field(
        default=None,
        description=(
            "Exit-method enum: 'fixed_sl_tp', 'triple_barrier', "
            "'trailing_with_signal_flip', 'triple_barrier_with_trail', "
            "'signal_flip_with_safety', 'spread_with_adf_break', "
            "'spread_with_drift_break'. None = inherit from "
            "strategies.strategy_family_defaults for the strategy's family. "
            "Watchdog dispatches on this field."
        ),
    )
    rationale: str = ""
    inputs_summary: dict[str, Any] = Field(default_factory=dict)
    venue: str | None = Field(default=None, description=_VENUE_DESCRIPTION)
    created_at: datetime


class SignalIntentSizedPayload(BaseModel):
    """Intent after the position sizer has determined quantity."""

    model_config = {"frozen": True}

    intent_id: str
    symbol: str
    direction: str
    strategy_id: str
    quantity: Decimal = Field(ge=0)
    notional_value: Decimal = Field(ge=0)
    risk_per_trade_pct: Decimal
    sizing_method: str
    # Forwarded unchanged from the upstream intent_created envelope —
    # see SignalIntentCreatedPayload.barrier_state for schema details.
    # The sizer doesn't read this field; it just propagates it so the
    # eventual PositionUpdatedPayload can carry it to portfolio-state.
    barrier_state: dict[str, Any] | None = None
    trail_atr_mult: float | None = Field(
        default=None,
        description=(
            "ATR multiplier for the trailing stop (e.g., 2.0 = trail 2 ATRs behind HWM). "
            "None when exit_method doesn't use trailing. Forwarded unchanged through "
            "sized/approved envelopes; persisted on PositionUpdatedPayload at fill so "
            "portfolio-state-svc can initialize trailing_stop_state on open. "
            "See order-management spec §2."
        ),
    )
    atr_at_entry: Decimal | None = Field(
        default=None,
        description=(
            "Snapshot of ATR at the bar of intent emission (typically computed by "
            "strategy-decision-agent as ~2.5% of entry_price as a retail-cap "
            "approximation). Used by portfolio-state-svc to compute the initial "
            "trail price. None when exit_method doesn't use trailing."
        ),
    )
    trail_distance_bps: int | None = Field(
        default=None,
        gt=0,
        le=10_000,
        description=(
            "Trailing-stop distance in basis points of the high-water mark, as an "
            "ALTERNATIVE to the ATR pair above: 200 = trail 2% behind the HWM. "
            "Unlike trail_atr_mult the distance is proportional, so it widens as "
            "the position runs instead of silently tightening. Set by the operator's "
            "manual chart orders, which have no ATR to trail against; strategies "
            "keep using trail_atr_mult. When both are set, bps wins. "
            "See order-management spec §2."
        ),
    )
    venue: str | None = Field(default=None, description=_VENUE_DESCRIPTION)
    sized_at: datetime


class SignalIntentApprovedPayload(BaseModel):
    """Intent approved by the risk engine."""

    model_config = {"frozen": True}

    intent_id: str
    symbol: str
    direction: str
    strategy_id: str
    quantity: Decimal = Field(ge=0)
    notional_value: Decimal = Field(ge=0)
    risk_checks_passed: list[str] = Field(default_factory=list)
    # Forwarded unchanged from the upstream intent_sized envelope —
    # see SignalIntentCreatedPayload.barrier_state for schema details.
    # The risk engine doesn't gate on this field; it just propagates it
    # downstream to execution-svc.
    barrier_state: dict[str, Any] | None = None
    trail_atr_mult: float | None = Field(
        default=None,
        description=(
            "ATR multiplier for the trailing stop (e.g., 2.0 = trail 2 ATRs behind HWM). "
            "None when exit_method doesn't use trailing. Forwarded unchanged through "
            "sized/approved envelopes; persisted on PositionUpdatedPayload at fill so "
            "portfolio-state-svc can initialize trailing_stop_state on open. "
            "See order-management spec §2."
        ),
    )
    atr_at_entry: Decimal | None = Field(
        default=None,
        description=(
            "Snapshot of ATR at the bar of intent emission (typically computed by "
            "strategy-decision-agent as ~2.5% of entry_price as a retail-cap "
            "approximation). Used by portfolio-state-svc to compute the initial "
            "trail price. None when exit_method doesn't use trailing."
        ),
    )
    trail_distance_bps: int | None = Field(
        default=None,
        gt=0,
        le=10_000,
        description=(
            "Trailing-stop distance in basis points of the high-water mark, as an "
            "ALTERNATIVE to the ATR pair above: 200 = trail 2% behind the HWM. "
            "Unlike trail_atr_mult the distance is proportional, so it widens as "
            "the position runs instead of silently tightening. Set by the operator's "
            "manual chart orders, which have no ATR to trail against; strategies "
            "keep using trail_atr_mult. When both are set, bps wins. "
            "See order-management spec §2."
        ),
    )
    leverage: float | None = Field(
        default=None,
        ge=0.1,
        le=20.0,
        description=(
            "Per-position leverage forwarded from SignalIntentCreatedPayload. "
            "None = use exchange default. Computed by leverage_calculator in "
            "Phase 4 of the order-management architecture."
        ),
    )
    exit_method: str | None = Field(
        default=None,
        description=(
            "Exit-method enum forwarded from SignalIntentCreatedPayload. "
            "Forwarded unchanged so execution-svc and portfolio-state-svc "
            "receive the full intent context without re-subscribing to created."
        ),
    )
    venue: str | None = Field(default=None, description=_VENUE_DESCRIPTION)
    approved_at: datetime


class SignalIntentRejectedPayload(BaseModel):
    """Intent rejected by the risk engine."""

    model_config = {"frozen": True}

    intent_id: str
    symbol: str
    direction: str
    strategy_id: str
    rejection_reason: str
    risk_checks_failed: list[str] = Field(default_factory=list)
    venue: str | None = Field(default=None, description=_VENUE_DESCRIPTION)
    rejected_at: datetime
