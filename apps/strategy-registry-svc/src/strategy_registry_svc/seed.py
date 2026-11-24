"""Seed the strategy registry with a small, textbook example catalog.

Usage:
    python -m strategy_registry_svc.seed

The examples exist so a fresh install has something to backtest, evaluate and
paper-trade. Their parameters are the classic textbook defaults (RSI 14 with
30/70 bands, Bollinger 20/2, Donchian-style breakouts, 12-month time-series
momentum scaled to hourly bars). None of them is tuned, and none is a
recommendation.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from platform_config import get_clock, get_session, init_db
from platform_config.settings import PlatformSettings
from platform_models.enums import PromotionStage
from platform_observability import get_logger
from strategy_registry_svc.models import Strategy

logger = get_logger(__name__)

SEED_AUTHOR = "seed"
SEED_ALLOCATION_PCT = 10.0


def _bound(low: float, high: float, step: float, default: float) -> dict[str, float]:
    return {"min": low, "max": high, "step": step, "default": default}


def _example(
    now: datetime,
    *,
    strategy_id: str,
    name: str,
    family: str,
    description: str,
    symbol: str,
    bounds: dict[str, dict[str, float]],
    regimes: list[str],
) -> dict[str, Any]:
    """Build one seed row; ``parameters`` are the defaults declared in ``bounds``."""
    return {
        "strategy_id": strategy_id,
        "name": name,
        "family": family,
        "version_major": 1,
        "version_minor": 0,
        "version_patch": 0,
        "description": description,
        "parameters": {key: b["default"] for key, b in bounds.items()},
        "parameter_bounds": bounds,
        "symbols": [symbol],
        "intervals": ["1h"],
        "regime_compatibility": regimes,
        "current_stage": PromotionStage.PROPOSED,
        "is_active": True,
        "max_allocation_pct": SEED_ALLOCATION_PCT,
        "created_by": SEED_AUTHOR,
        "created_at": now,
        "updated_at": now,
    }


def _build_seed_strategies(now: datetime) -> list[dict[str, Any]]:
    """Return the example strategies, one per textbook family."""
    return [
        _example(
            now,
            strategy_id="example-momentum-v1",
            name="Example Momentum (RSI)",
            family="momentum",
            description=(
                "Textbook RSI momentum: long when RSI(14) crosses above the upper band, "
                "short below the lower band; ATR-based stop with a 2:1 reward/risk target."
            ),
            symbol="BTC-USDT",
            bounds={
                "rsi_upper": _bound(55, 80, 5, 70),
                "rsi_lower": _bound(20, 45, 5, 30),
                "atr_multiplier": _bound(1.0, 3.0, 0.5, 1.5),
                "reward_risk_ratio": _bound(1.0, 3.0, 0.5, 2.0),
            },
            regimes=["trending_up", "trending_down"],
        ),
        _example(
            now,
            strategy_id="example-meanrev-v1",
            name="Example Mean Reversion (Bollinger)",
            family="mean_reversion",
            description=(
                "Textbook Bollinger(20, 2) mean reversion: fade closes outside the bands "
                "when RSI(14) confirms an oversold or overbought market."
            ),
            symbol="ETH-USDT",
            bounds={
                "rsi_oversold": _bound(15, 40, 5, 30),
                "rsi_overbought": _bound(60, 85, 5, 70),
                "bb_pct_b_lower": _bound(-0.2, 0.2, 0.05, 0.0),
                "bb_pct_b_upper": _bound(0.8, 1.2, 0.05, 1.0),
            },
            regimes=["ranging"],
        ),
        _example(
            now,
            strategy_id="example-breakout-v1",
            name="Example Volatility Breakout",
            family="breakout",
            description=(
                "Textbook breakout: enter when price closes beyond the upper Bollinger band "
                "on above-average volume; ATR-based stop with a 2:1 reward/risk target."
            ),
            symbol="SOL-USDT",
            bounds={
                "volume_ratio_threshold": _bound(1.0, 3.0, 0.25, 1.5),
                "atr_multiplier": _bound(1.0, 3.0, 0.5, 2.0),
                "reward_risk_ratio": _bound(1.0, 3.0, 0.5, 2.0),
            },
            regimes=["breakout", "trending_up"],
        ),
        _example(
            now,
            strategy_id="example-tsmom-v1",
            name="Example Time-Series Momentum",
            family="tsmom",
            description=(
                "Time-series momentum (Moskowitz, Ooi and Pedersen, 2012): hold the sign "
                "of the trailing return over the lookback window."
            ),
            symbol="BTC-USDT",
            bounds={
                "lookback_bars": _bound(24, 720, 24, 168),
                "entry_threshold": _bound(0.0, 0.05, 0.01, 0.0),
                "stop_loss_pct": _bound(0.05, 0.20, 0.05, 0.10),
            },
            regimes=["trending_up", "trending_down", "breakout"],
        ),
    ]


async def seed() -> None:
    """Insert the example strategies."""
    settings = PlatformSettings()
    init_db(settings.database_url)
    now = get_clock().now()

    async with get_session() as session:
        strategies = _build_seed_strategies(now)
        for data in strategies:
            session.add(Strategy(**data))

    logger.info("seed_complete", strategies=len(strategies))


if __name__ == "__main__":
    asyncio.run(seed())
