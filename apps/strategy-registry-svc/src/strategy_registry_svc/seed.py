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

from platform_strategies.families import FAMILY_TEMPLATES, parameter_bounds
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from platform_config import get_clock, get_session, init_db
from platform_config.settings import PlatformSettings
from platform_models.enums import PromotionStage
from platform_observability import get_logger
from strategy_registry_svc.models import Strategy

logger = get_logger(__name__)

SEED_AUTHOR = "seed"
SEED_ALLOCATION_PCT = 10.0


def _example(
    now: datetime,
    *,
    strategy_id: str,
    name: str,
    family: str,
    description: str,
    symbol: str,
) -> dict[str, Any]:
    """Build one seed row from its family template; ``parameters`` are the template defaults."""
    template = FAMILY_TEMPLATES[family]
    bounds = parameter_bounds(family)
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
        "intervals": [template.default_interval],
        "regime_compatibility": list(template.regimes),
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
        ),
    ]


async def insert_missing(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    """Insert the rows whose ``strategy_id`` is not registered yet; how many were inserted."""
    added = 0
    for row in rows:
        statement = (
            insert(Strategy)
            .values(**row)
            .on_conflict_do_nothing(index_elements=["strategy_id"])
            .returning(Strategy.strategy_id)
        )
        if (await session.execute(statement)).first() is not None:
            added += 1
    return added


async def seed() -> None:
    """Insert the example strategies that are missing; running it again changes nothing."""
    settings = PlatformSettings()
    init_db(settings.database_url)
    now = get_clock().now()

    strategies = _build_seed_strategies(now)
    async with get_session() as session:
        added = await insert_missing(session, strategies)

    logger.info("seed_complete", added=added, skipped=len(strategies) - added)


if __name__ == "__main__":
    asyncio.run(seed())
