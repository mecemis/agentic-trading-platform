"""Shared domain enumerations for the crypto trading platform."""

from __future__ import annotations

from enum import StrEnum


class AssetClass(StrEnum):
    """Instrument asset class — drives calendar, cost model, and venue rules."""

    CRYPTO_PERP = "crypto_perp"
    CRYPTO_SPOT = "crypto_spot"
    US_EQUITY = "us_equity"


class TradingEnvironment(StrEnum):
    """Isolation boundary for order routing and state."""

    LIVE = "live"
    PAPER = "paper"
    BACKTEST = "backtest"
    SHADOW = "shadow"


class OrderSide(StrEnum):
    BUY = "buy"
    SELL = "sell"


class OrderType(StrEnum):
    MARKET = "market"
    LIMIT = "limit"
    STOP_MARKET = "stop_market"
    STOP_LIMIT = "stop_limit"


class OrderStatus(StrEnum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    PARTIAL_FILL = "partial_fill"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    EXPIRED = "expired"


class PositionSide(StrEnum):
    LONG = "long"
    SHORT = "short"
    FLAT = "flat"


class PositionType(StrEnum):
    DIRECTIONAL = "directional"
    HEDGE = "hedge"
    PAIR_LEG = "pair_leg"
    REBALANCE = "rebalance"


class PositionRelationship(StrEnum):
    INDEPENDENT = "independent"
    HEDGE_FOR = "hedge_for"
    PAIR_WITH = "pair_with"
    PARENT = "parent"
    CHILD = "child"


class Regime(StrEnum):
    TRENDING_UP = "trending_up"
    TRENDING_DOWN = "trending_down"
    RANGING = "ranging"
    BREAKOUT = "breakout"
    HIGH_VOLATILITY = "high_volatility"
    LOW_LIQUIDITY = "low_liquidity"
    RISK_OFF = "risk_off"


class PromotionStage(StrEnum):
    """Strategy lifecycle stages from proposal to live trading."""

    PROPOSED = "proposed"
    BACKTESTED = "backtested"
    WALK_FORWARD = "walk_forward"
    WF_VALIDATED = "wf_validated"
    SANDBOX = "sandbox"
    SB_VALIDATED = "sb_validated"
    SHADOW = "shadow"
    SH_VALIDATED = "sh_validated"
    APPROVED = "approved"
    LIVE = "live"
    RETIRED = "retired"


class Direction(StrEnum):
    LONG = "long"
    SHORT = "short"
    CLOSE_LONG = "close_long"
    CLOSE_SHORT = "close_short"


class Urgency(StrEnum):
    IMMEDIATE = "immediate"
    LIMIT_PATIENT = "limit_patient"
    CONDITIONAL = "conditional"


class TimeHorizon(StrEnum):
    SCALP = "scalp"
    INTRADAY = "intraday"
    SWING = "swing"
