"""Seed data script for strategy registry.

Usage:
    python -m strategy_registry_svc.seed
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from sqlalchemy import text

from platform_config import get_clock, get_session, init_db
from platform_config.settings import PlatformSettings
from platform_models.enums import PromotionStage
from platform_observability import get_logger
from strategy_registry_svc.models import PromotionRecord, Strategy

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)


def _build_seed_strategies(now) -> list[dict]:
    """Return seed strategy definitions."""
    return [
        {
            "strategy_id": "momentum-btc-v1",
            "name": "BTC Momentum Strategy v1",
            "family": "momentum",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Trend-following momentum strategy for BTC-USDT. "
                "Uses RSI, MACD, and volume-weighted momentum to identify "
                "sustained directional moves."
            ),
            "parameters": {
                "lookback_period": 50,
                "rsi_threshold_buy": 55,
                "rsi_threshold_sell": 45,
                "macd_fast": 12,
                "macd_slow": 26,
                "macd_signal": 9,
                "volume_ma_period": 20,
                "stop_loss_pct": 2.5,
                "take_profit_pct": 5.0,
            },
            "parameter_bounds": {
                "lookback_period": {"min": 10, "max": 200, "step": 5, "default": 50},
                "rsi_threshold_buy": {"min": 50, "max": 70, "step": 1, "default": 55},
                "rsi_threshold_sell": {"min": 30, "max": 50, "step": 1, "default": 45},
                "macd_fast": {"min": 6, "max": 20, "step": 1, "default": 12},
                "macd_slow": {"min": 20, "max": 40, "step": 1, "default": 26},
                "macd_signal": {"min": 5, "max": 15, "step": 1, "default": 9},
                "volume_ma_period": {"min": 10, "max": 50, "step": 5, "default": 20},
                "stop_loss_pct": {"min": 1.0, "max": 5.0, "step": 0.5, "default": 2.5},
                "take_profit_pct": {"min": 2.0, "max": 10.0, "step": 0.5, "default": 5.0},
            },
            "symbols": ["BTC-USDT"],
            "intervals": ["1h", "4h"],
            "regime_compatibility": ["trending_up", "breakout"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": 25.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        {
            "strategy_id": "mean-rev-eth-v1",
            "name": "ETH Mean Reversion Strategy v1",
            "family": "mean_reversion",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Mean reversion strategy for ETH-USDT. "
                "Identifies overextended moves using Bollinger Bands and z-score "
                "of price deviation from VWAP."
            ),
            "parameters": {
                "bb_period": 20,
                "bb_std_dev": 2.0,
                "zscore_entry": 2.0,
                "zscore_exit": 0.5,
                "vwap_lookback": 24,
                "max_holding_periods": 12,
                "stop_loss_pct": 3.0,
            },
            "parameter_bounds": {
                "bb_period": {"min": 10, "max": 50, "step": 5, "default": 20},
                "bb_std_dev": {"min": 1.5, "max": 3.0, "step": 0.25, "default": 2.0},
                "zscore_entry": {"min": 1.5, "max": 3.0, "step": 0.25, "default": 2.0},
                "zscore_exit": {"min": 0.0, "max": 1.0, "step": 0.1, "default": 0.5},
                "vwap_lookback": {"min": 12, "max": 48, "step": 4, "default": 24},
                "max_holding_periods": {"min": 4, "max": 24, "step": 2, "default": 12},
                "stop_loss_pct": {"min": 1.0, "max": 5.0, "step": 0.5, "default": 3.0},
            },
            "symbols": ["ETH-USDT"],
            "intervals": ["1h"],
            "regime_compatibility": ["ranging"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": 20.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        {
            "strategy_id": "breakout-sol-v1",
            "name": "SOL Breakout Strategy v1",
            "family": "breakout",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Breakout strategy for SOL-USDT. "
                "Detects consolidation ranges using ATR and enters on high-volume "
                "breakouts confirmed by order flow imbalance."
            ),
            "parameters": {
                "atr_period": 14,
                "consolidation_threshold": 0.6,
                "volume_spike_multiplier": 2.0,
                "breakout_confirmation_bars": 3,
                "trailing_stop_atr_mult": 2.5,
                "position_scale_in": False,
            },
            "parameter_bounds": {
                "atr_period": {"min": 7, "max": 28, "step": 1, "default": 14},
                "consolidation_threshold": {"min": 0.3, "max": 1.0, "step": 0.1, "default": 0.6},
                "volume_spike_multiplier": {"min": 1.5, "max": 4.0, "step": 0.5, "default": 2.0},
                "breakout_confirmation_bars": {"min": 1, "max": 5, "step": 1, "default": 3},
                "trailing_stop_atr_mult": {"min": 1.5, "max": 4.0, "step": 0.5, "default": 2.5},
            },
            "symbols": ["SOL-USDT"],
            "intervals": ["15m", "1h"],
            "regime_compatibility": ["breakout", "trending_up"],
            "current_stage": PromotionStage.SANDBOX,
            "is_active": True,
            "max_allocation_pct": 15.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        # ------------------------------------------------------------------
        # v2 strategies — opt into the triple-barrier exit method
        # (López de Prado §3.4). Volatility-scaled PT/SL plus a time
        # barrier replace the fixed-pct exits used by their v1 parents.
        # The mutator can evolve atr_period / pt_atr_mult / sl_atr_mult /
        # max_holding_bars within the bounds declared below.
        # ------------------------------------------------------------------
        {
            "strategy_id": "momentum-btc-v2",
            "name": "BTC Momentum Strategy v2 (Triple Barrier)",
            "family": "momentum",
            "version_major": 2,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Trend-following momentum strategy for BTC-USDT with "
                "volatility-scaled exits per López de Prado §3.4. "
                "PT/SL barriers are k * ATR/entry_price wide, plus a "
                "time barrier limits holding period."
            ),
            "parameters": {
                "lookback_period": 50,
                "rsi_threshold_buy": 55,
                "rsi_threshold_sell": 45,
                "macd_fast": 12,
                "macd_slow": 26,
                "macd_signal": 9,
                "volume_ma_period": 20,
                "exit_method": "triple_barrier",
                "atr_period": 14,
                "pt_atr_mult": 2.0,
                "sl_atr_mult": 1.5,
                "max_holding_bars": 48,
            },
            "parameter_bounds": {
                "lookback_period": {"min": 10, "max": 200, "step": 5, "default": 50},
                "rsi_threshold_buy": {"min": 50, "max": 70, "step": 1, "default": 55},
                "rsi_threshold_sell": {"min": 30, "max": 50, "step": 1, "default": 45},
                "macd_fast": {"min": 6, "max": 20, "step": 1, "default": 12},
                "macd_slow": {"min": 20, "max": 40, "step": 1, "default": 26},
                "macd_signal": {"min": 5, "max": 15, "step": 1, "default": 9},
                "volume_ma_period": {"min": 10, "max": 50, "step": 5, "default": 20},
                "atr_period": {"min": 7, "max": 28, "step": 1, "default": 14},
                "pt_atr_mult": {"min": 1.0, "max": 4.0, "step": 0.25, "default": 2.0},
                "sl_atr_mult": {"min": 0.5, "max": 3.0, "step": 0.25, "default": 1.5},
                "max_holding_bars": {"min": 12, "max": 168, "step": 6, "default": 48},
            },
            "symbols": ["BTC-USDT"],
            "intervals": ["1h", "4h"],
            "regime_compatibility": ["trending_up", "breakout"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": 25.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        {
            "strategy_id": "mean-rev-eth-v2",
            "name": "ETH Mean Reversion Strategy v2 (Triple Barrier)",
            "family": "mean_reversion",
            "version_major": 2,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Mean reversion strategy for ETH-USDT with "
                "volatility-scaled exits per López de Prado §3.4. "
                "Replaces fixed stop_loss_pct with ATR-scaled barriers "
                "to adapt to regime changes."
            ),
            "parameters": {
                "bb_period": 20,
                "bb_std_dev": 2.0,
                "zscore_entry": 2.0,
                "zscore_exit": 0.5,
                "vwap_lookback": 24,
                "max_holding_periods": 12,
                "exit_method": "triple_barrier",
                "atr_period": 14,
                "pt_atr_mult": 2.0,
                "sl_atr_mult": 1.5,
                "max_holding_bars": 48,
            },
            "parameter_bounds": {
                "bb_period": {"min": 10, "max": 50, "step": 5, "default": 20},
                "bb_std_dev": {"min": 1.5, "max": 3.0, "step": 0.25, "default": 2.0},
                "zscore_entry": {"min": 1.5, "max": 3.0, "step": 0.25, "default": 2.0},
                "zscore_exit": {"min": 0.0, "max": 1.0, "step": 0.1, "default": 0.5},
                "vwap_lookback": {"min": 12, "max": 48, "step": 4, "default": 24},
                "max_holding_periods": {"min": 4, "max": 24, "step": 2, "default": 12},
                "atr_period": {"min": 7, "max": 28, "step": 1, "default": 14},
                "pt_atr_mult": {"min": 1.0, "max": 4.0, "step": 0.25, "default": 2.0},
                "sl_atr_mult": {"min": 0.5, "max": 3.0, "step": 0.25, "default": 1.5},
                "max_holding_bars": {"min": 12, "max": 168, "step": 6, "default": 48},
            },
            "symbols": ["ETH-USDT"],
            "intervals": ["1h"],
            "regime_compatibility": ["ranging"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": 20.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        {
            "strategy_id": "breakout-sol-v2",
            "name": "SOL Breakout Strategy v2 (Triple Barrier)",
            "family": "breakout",
            "version_major": 2,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Breakout strategy for SOL-USDT with "
                "volatility-scaled exits per López de Prado §3.4. "
                "Replaces trailing_stop_atr_mult with ATR-scaled PT/SL "
                "and a hard time-barrier."
            ),
            "parameters": {
                "atr_period": 14,
                "consolidation_threshold": 0.6,
                "volume_spike_multiplier": 2.0,
                "breakout_confirmation_bars": 3,
                "position_scale_in": False,
                "exit_method": "triple_barrier",
                "pt_atr_mult": 2.0,
                "sl_atr_mult": 1.5,
                "max_holding_bars": 48,
            },
            "parameter_bounds": {
                "atr_period": {"min": 7, "max": 28, "step": 1, "default": 14},
                "consolidation_threshold": {"min": 0.3, "max": 1.0, "step": 0.1, "default": 0.6},
                "volume_spike_multiplier": {"min": 1.5, "max": 4.0, "step": 0.5, "default": 2.0},
                "breakout_confirmation_bars": {"min": 1, "max": 5, "step": 1, "default": 3},
                "pt_atr_mult": {"min": 1.0, "max": 4.0, "step": 0.25, "default": 2.0},
                "sl_atr_mult": {"min": 0.5, "max": 3.0, "step": 0.25, "default": 1.5},
                "max_holding_bars": {"min": 12, "max": 168, "step": 6, "default": 48},
            },
            "symbols": ["SOL-USDT"],
            "intervals": ["15m", "1h"],
            "regime_compatibility": ["breakout", "trending_up"],
            "current_stage": PromotionStage.SANDBOX,
            "is_active": True,
            "max_allocation_pct": 15.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        {
            "strategy_id": "trend-multi-v1",
            "name": "Multi-Asset Trend Following v1",
            "family": "trend_following",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Multi-asset trend following strategy for BTC-USDT and ETH-USDT. "
                "Uses a combination of moving average crossovers, ADX strength, "
                "and correlation-adjusted sizing across both assets."
            ),
            "parameters": {
                "fast_ma": 20,
                "slow_ma": 50,
                "adx_threshold": 25,
                "adx_period": 14,
                "correlation_lookback": 30,
                "max_correlation_exposure": 0.7,
                "stop_loss_pct": 3.0,
                "take_profit_pct": 8.0,
            },
            "parameter_bounds": {
                "fast_ma": {"min": 5, "max": 50, "step": 5, "default": 20},
                "slow_ma": {"min": 20, "max": 200, "step": 10, "default": 50},
                "adx_threshold": {"min": 15, "max": 40, "step": 5, "default": 25},
                "adx_period": {"min": 7, "max": 28, "step": 1, "default": 14},
                "correlation_lookback": {"min": 14, "max": 60, "step": 7, "default": 30},
                "max_correlation_exposure": {"min": 0.3, "max": 1.0, "step": 0.1, "default": 0.7},
                "stop_loss_pct": {"min": 1.0, "max": 5.0, "step": 0.5, "default": 3.0},
                "take_profit_pct": {"min": 3.0, "max": 15.0, "step": 1.0, "default": 8.0},
            },
            "symbols": ["BTC-USDT", "ETH-USDT"],
            "intervals": ["4h", "1d"],
            "regime_compatibility": ["trending_up", "trending_down"],
            "current_stage": PromotionStage.PROPOSED,
            "is_active": True,
            "max_allocation_pct": 30.0,
            "created_by": "learning-agent",
            "created_at": now,
            "updated_at": now,
        },
        {
            "strategy_id": "pairs-eth-btc-v1",
            "name": "ETH-BTC Pairs Trading v1",
            "family": "pairs_trading",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Cointegration-based pairs trading on ETH-USDT vs BTC-USDT. "
                "Long spread when z-score < -1, short when > +1, exit at z=0. "
                "Hedge ratio re-computed from initial lookback window. "
                "Reference: Chan, Algorithmic Trading (2013), Ch. 2-3."
            ),
            "parameters": {
                "lookback": 20,
                "entry_zscore": 1.0,
                "exit_zscore": 0.0,
                "partner_symbol": "BTC-USDT",
            },
            "parameter_bounds": {
                "lookback": {"min": 10, "max": 60, "step": 5, "default": 20},
                "entry_zscore": {"min": 0.5, "max": 2.5, "step": 0.25, "default": 1.0},
                "exit_zscore": {"min": -0.5, "max": 1.0, "step": 0.25, "default": 0.0},
            },
            "symbols": ["ETH-USDT"],
            "intervals": ["1h"],
            "regime_compatibility": ["ranging"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": 10.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        # ------------------------------------------------------------------
        # Time-series momentum (TSMOM) — Moskowitz/Pedersen 2012, Chan §6.
        # Single-symbol trend-follower with vol-scaled sizing. The
        # mutator can evolve lookback_bars / entry_threshold /
        # vol_lookback_bars / target_annual_vol / rebalance_every_bars
        # within the bounds declared below.
        # ------------------------------------------------------------------
        {
            "strategy_id": "tsmom-btc-v1",
            "name": "BTC Time-Series Momentum v1",
            "family": "tsmom",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Time-Series Momentum on BTC-USDT (Moskowitz/Pedersen 2012, "
                "Chan §6). 1-week (168h) lookback return drives sign of position; "
                "size inversely scaled to realized vol with 15% annual target."
            ),
            "parameters": {
                "lookback_bars": 168,
                "entry_threshold": 0.0,
                "vol_lookback_bars": 24,
                "target_annual_vol": 0.15,
                "rebalance_every_bars": 24,
            },
            "parameter_bounds": {
                "lookback_bars": {"min": 24, "max": 720, "step": 24, "default": 168},
                "entry_threshold": {"min": 0.0, "max": 0.05, "step": 0.005, "default": 0.0},
                "vol_lookback_bars": {"min": 12, "max": 168, "step": 12, "default": 24},
                "target_annual_vol": {"min": 0.05, "max": 0.30, "step": 0.05, "default": 0.15},
                "rebalance_every_bars": {"min": 6, "max": 168, "step": 6, "default": 24},
            },
            "symbols": ["BTC-USDT"],
            "intervals": ["1h"],
            "regime_compatibility": ["trending_up", "trending_down", "breakout"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": 20.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        {
            "strategy_id": "tsmom-eth-v1",
            "name": "ETH Time-Series Momentum v1",
            "family": "tsmom",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Time-Series Momentum on ETH-USDT (Moskowitz/Pedersen 2012, "
                "Chan §6). 1-week (168h) lookback return drives sign of position; "
                "size inversely scaled to realized vol with 15% annual target."
            ),
            "parameters": {
                "lookback_bars": 168,
                "entry_threshold": 0.0,
                "vol_lookback_bars": 24,
                "target_annual_vol": 0.15,
                "rebalance_every_bars": 24,
            },
            "parameter_bounds": {
                "lookback_bars": {"min": 24, "max": 720, "step": 24, "default": 168},
                "entry_threshold": {"min": 0.0, "max": 0.05, "step": 0.005, "default": 0.0},
                "vol_lookback_bars": {"min": 12, "max": 168, "step": 12, "default": 24},
                "target_annual_vol": {"min": 0.05, "max": 0.30, "step": 0.05, "default": 0.15},
                "rebalance_every_bars": {"min": 6, "max": 168, "step": 6, "default": 24},
            },
            "symbols": ["ETH-USDT"],
            "intervals": ["1h"],
            "regime_compatibility": ["trending_up", "trending_down", "breakout"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": 15.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        # ------------------------------------------------------------------
        # Phase 1 batch 2 — TSMOM extended to high-volatility alts and
        # pairs trading extended to L1-vs-L1 / exchange-token-vs-BTC.
        # All 4 share their algorithm code with existing parents
        # (tsmom-btc-v1, pairs-eth-btc-v1); only seed metadata changes.
        # max_allocation_pct trimmed for higher-vol underlyings.
        # ------------------------------------------------------------------
        {
            "strategy_id": "tsmom-sol-v1",
            "name": "SOL Time-Series Momentum v1",
            "family": "tsmom",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Time-Series Momentum on SOL-USDT (Moskowitz/Pedersen 2012, "
                "Chan §6). 1-week (168h) lookback return drives sign of position; "
                "size inversely scaled to realized vol with 15% annual target. "
                "Lower max_allocation_pct than BTC/ETH due to higher realized vol."
            ),
            "parameters": {
                "lookback_bars": 168,
                "entry_threshold": 0.0,
                "vol_lookback_bars": 24,
                "target_annual_vol": 0.15,
                "rebalance_every_bars": 24,
            },
            "parameter_bounds": {
                "lookback_bars": {"min": 24, "max": 720, "step": 24, "default": 168},
                "entry_threshold": {"min": 0.0, "max": 0.05, "step": 0.005, "default": 0.0},
                "vol_lookback_bars": {"min": 12, "max": 168, "step": 12, "default": 24},
                "target_annual_vol": {"min": 0.05, "max": 0.30, "step": 0.05, "default": 0.15},
                "rebalance_every_bars": {"min": 6, "max": 168, "step": 6, "default": 24},
            },
            "symbols": ["SOL-USDT"],
            "intervals": ["1h"],
            "regime_compatibility": ["trending_up", "trending_down", "breakout"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": 10.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        {
            "strategy_id": "tsmom-bnb-v1",
            "name": "BNB Time-Series Momentum v1",
            "family": "tsmom",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Time-Series Momentum on BNB-USDT (Moskowitz/Pedersen 2012, "
                "Chan §6). 1-week (168h) lookback return drives sign of position; "
                "size inversely scaled to realized vol with 15% annual target."
            ),
            "parameters": {
                "lookback_bars": 168,
                "entry_threshold": 0.0,
                "vol_lookback_bars": 24,
                "target_annual_vol": 0.15,
                "rebalance_every_bars": 24,
            },
            "parameter_bounds": {
                "lookback_bars": {"min": 24, "max": 720, "step": 24, "default": 168},
                "entry_threshold": {"min": 0.0, "max": 0.05, "step": 0.005, "default": 0.0},
                "vol_lookback_bars": {"min": 12, "max": 168, "step": 12, "default": 24},
                "target_annual_vol": {"min": 0.05, "max": 0.30, "step": 0.05, "default": 0.15},
                "rebalance_every_bars": {"min": 6, "max": 168, "step": 6, "default": 24},
            },
            "symbols": ["BNB-USDT"],
            "intervals": ["1h"],
            "regime_compatibility": ["trending_up", "trending_down", "breakout"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": 10.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        {
            "strategy_id": "pairs-sol-eth-v1",
            "name": "SOL-ETH Pairs Trading v1",
            "family": "pairs_trading",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Cointegration-based pairs trading on SOL-USDT vs ETH-USDT. "
                "Long spread when z-score < -1, short when > +1, exit at z=0. "
                "Hedge ratio re-computed from initial lookback window. "
                "Both are large-cap L1s — may show cointegration. "
                "Reference: Chan, Algorithmic Trading (2013), Ch. 2-3."
            ),
            "parameters": {
                "lookback": 20,
                "entry_zscore": 1.0,
                "exit_zscore": 0.0,
                "partner_symbol": "ETH-USDT",
            },
            "parameter_bounds": {
                "lookback": {"min": 10, "max": 60, "step": 5, "default": 20},
                "entry_zscore": {"min": 0.5, "max": 2.5, "step": 0.25, "default": 1.0},
                "exit_zscore": {"min": -0.5, "max": 1.0, "step": 0.25, "default": 0.0},
            },
            "symbols": ["SOL-USDT"],
            "intervals": ["1h"],
            "regime_compatibility": ["ranging"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": 8.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        {
            "strategy_id": "pairs-bnb-btc-v1",
            "name": "BNB-BTC Pairs Trading v1",
            "family": "pairs_trading",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": (
                "Cointegration-based pairs trading on BNB-USDT vs BTC-USDT. "
                "Long spread when z-score < -1, short when > +1, exit at z=0. "
                "Hedge ratio re-computed from initial lookback window. "
                "BNB is exchange-token-correlated to BTC. "
                "Reference: Chan, Algorithmic Trading (2013), Ch. 2-3."
            ),
            "parameters": {
                "lookback": 20,
                "entry_zscore": 1.0,
                "exit_zscore": 0.0,
                "partner_symbol": "BTC-USDT",
            },
            "parameter_bounds": {
                "lookback": {"min": 10, "max": 60, "step": 5, "default": 20},
                "entry_zscore": {"min": 0.5, "max": 2.5, "step": 0.25, "default": 1.0},
                "exit_zscore": {"min": -0.5, "max": 1.0, "step": 0.25, "default": 0.0},
            },
            "symbols": ["BNB-USDT"],
            "intervals": ["1h"],
            "regime_compatibility": ["ranging"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": 8.0,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        },
        # ------------------------------------------------------------------
        # Phase 0.5 batch B — funding-rate arbitrage on Binance USDT-M
        # perpetuals. One parent per symbol (BTC / ETH / SOL / BNB / DOGE /
        # AVAX / ADA), all sharing the algorithm in
        # ``backtest_engine_svc.funding_arb``. Reference: Makarov & Schoar,
        # JFE 2020. max_allocation_pct trimmed for higher-vol underlyings.
        # ------------------------------------------------------------------
        *_build_funding_arb_seeds(now),
    ]


def _build_funding_arb_seeds(now) -> list[dict]:
    """Return the 7 funding-arb parent strategies (one per symbol)."""
    base_description = (
        "Funding rate arbitrage on Binance USDT-M perpetuals. Short when "
        "funding is consistently positive (collect from longs), long when "
        "negative. Reference: Makarov & Schoar, JFE 2020."
    )
    base_parameters = {
        "lookback_events": 21,
        "entry_threshold": 0.00005,
        "exit_threshold": 0.00002,
        "rebalance_every_bars": 8,
    }
    base_parameter_bounds = {
        "lookback_events": {"min": 6, "max": 84, "step": 3, "default": 21},
        "entry_threshold": {"min": 0.00001, "max": 0.001, "step": 0.00001, "default": 0.00005},
        "exit_threshold": {"min": 0.0, "max": 0.0005, "step": 0.00001, "default": 0.00002},
        "rebalance_every_bars": {"min": 4, "max": 24, "step": 4, "default": 8},
    }
    # (strategy_id, name, symbol, max_allocation_pct)
    specs: list[tuple[str, str, str, float]] = [
        ("funding-arb-btc-v1", "BTC Funding Rate Arbitrage v1", "BTC-USDT", 15.0),
        ("funding-arb-eth-v1", "ETH Funding Rate Arbitrage v1", "ETH-USDT", 12.0),
        ("funding-arb-sol-v1", "SOL Funding Rate Arbitrage v1", "SOL-USDT", 10.0),
        ("funding-arb-bnb-v1", "BNB Funding Rate Arbitrage v1", "BNB-USDT", 10.0),
        ("funding-arb-doge-v1", "DOGE Funding Rate Arbitrage v1", "DOGE-USDT", 8.0),
        ("funding-arb-avax-v1", "AVAX Funding Rate Arbitrage v1", "AVAX-USDT", 8.0),
        ("funding-arb-ada-v1", "ADA Funding Rate Arbitrage v1", "ADA-USDT", 8.0),
    ]
    return [
        {
            "strategy_id": strategy_id,
            "name": name,
            "family": "funding_arb",
            "version_major": 1,
            "version_minor": 0,
            "version_patch": 0,
            "description": base_description,
            "parameters": dict(base_parameters),
            "parameter_bounds": {k: dict(v) for k, v in base_parameter_bounds.items()},
            "symbols": [symbol],
            "intervals": ["1h"],
            "regime_compatibility": ["ranging", "trending_up", "trending_down"],
            "current_stage": PromotionStage.APPROVED,
            "is_active": True,
            "max_allocation_pct": max_alloc,
            "created_by": "operator",
            "created_at": now,
            "updated_at": now,
        }
        for strategy_id, name, symbol, max_alloc in specs
    ]


def _build_seed_promotion_records(now) -> list[dict]:
    """Return seed promotion records for strategies that have been promoted."""
    return [
        # momentum-btc-v1: proposed -> ... -> approved
        {
            "strategy_id": "momentum-btc-v1",
            "from_stage": "proposed",
            "to_stage": "backtested",
            "promoted_by": "operator",
            "gate_checks": {"sharpe_ratio": 1.8, "max_drawdown": -12.5},
            "evaluation_summary": {"backtest_period": "2024-01-01 to 2024-12-31", "trades": 142},
            "notes": "Strong backtest performance",
            "promoted_at": now,
        },
        {
            "strategy_id": "momentum-btc-v1",
            "from_stage": "backtested",
            "to_stage": "walk_forward",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "momentum-btc-v1",
            "from_stage": "walk_forward",
            "to_stage": "wf_validated",
            "promoted_by": "operator",
            "gate_checks": {"wf_efficiency": 0.82},
            "evaluation_summary": {"walk_forward_windows": 6},
            "notes": "WF efficiency above 0.7 threshold",
            "promoted_at": now,
        },
        {
            "strategy_id": "momentum-btc-v1",
            "from_stage": "wf_validated",
            "to_stage": "sandbox",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "momentum-btc-v1",
            "from_stage": "sandbox",
            "to_stage": "sb_validated",
            "promoted_by": "operator",
            "gate_checks": {"sandbox_pnl": 3200.0},
            "evaluation_summary": {"sandbox_days": 14},
            "notes": "Positive sandbox PnL",
            "promoted_at": now,
        },
        {
            "strategy_id": "momentum-btc-v1",
            "from_stage": "sb_validated",
            "to_stage": "shadow",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "momentum-btc-v1",
            "from_stage": "shadow",
            "to_stage": "sh_validated",
            "promoted_by": "operator",
            "gate_checks": {"shadow_tracking_error": 0.02},
            "evaluation_summary": {"shadow_days": 7},
            "notes": "Shadow tracking error within limits",
            "promoted_at": now,
        },
        {
            "strategy_id": "momentum-btc-v1",
            "from_stage": "sh_validated",
            "to_stage": "approved",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": "Approved for paper trading",
            "promoted_at": now,
        },
        # mean-rev-eth-v1: proposed -> ... -> approved
        {
            "strategy_id": "mean-rev-eth-v1",
            "from_stage": "proposed",
            "to_stage": "backtested",
            "promoted_by": "operator",
            "gate_checks": {"sharpe_ratio": 1.5, "max_drawdown": -8.2},
            "evaluation_summary": {"backtest_period": "2024-01-01 to 2024-12-31"},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "mean-rev-eth-v1",
            "from_stage": "backtested",
            "to_stage": "walk_forward",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "mean-rev-eth-v1",
            "from_stage": "walk_forward",
            "to_stage": "wf_validated",
            "promoted_by": "operator",
            "gate_checks": {"wf_efficiency": 0.75},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "mean-rev-eth-v1",
            "from_stage": "wf_validated",
            "to_stage": "sandbox",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "mean-rev-eth-v1",
            "from_stage": "sandbox",
            "to_stage": "sb_validated",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "mean-rev-eth-v1",
            "from_stage": "sb_validated",
            "to_stage": "shadow",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "mean-rev-eth-v1",
            "from_stage": "shadow",
            "to_stage": "sh_validated",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "mean-rev-eth-v1",
            "from_stage": "sh_validated",
            "to_stage": "approved",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": "Approved for paper trading",
            "promoted_at": now,
        },
        # breakout-sol-v1: proposed -> backtested -> walk_forward -> wf_validated -> sandbox
        {
            "strategy_id": "breakout-sol-v1",
            "from_stage": "proposed",
            "to_stage": "backtested",
            "promoted_by": "operator",
            "gate_checks": {"sharpe_ratio": 1.3},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "breakout-sol-v1",
            "from_stage": "backtested",
            "to_stage": "walk_forward",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "breakout-sol-v1",
            "from_stage": "walk_forward",
            "to_stage": "wf_validated",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": None,
            "promoted_at": now,
        },
        {
            "strategy_id": "breakout-sol-v1",
            "from_stage": "wf_validated",
            "to_stage": "sandbox",
            "promoted_by": "operator",
            "gate_checks": {},
            "evaluation_summary": {},
            "notes": "Entering sandbox validation",
            "promoted_at": now,
        },
    ]


async def seed() -> None:
    """Seed the strategy registry with sample data.

    Also bootstraps the autonomous-evolution loop by mirroring each active
    strategy into ``strategies.strategy_candidates``. Without this, the
    mutator and promoter find no parent rows to attach evaluation reports
    to and the Phase-6 loop is silently inert (see runbook F8).
    """
    settings = PlatformSettings()
    init_db(settings.database_url)

    clock = get_clock()
    now = clock.now()

    async with get_session() as session:
        strategies = _build_seed_strategies(now)
        for data in strategies:
            strategy = Strategy(**data)
            session.add(strategy)

        records = _build_seed_promotion_records(now)
        for data in records:
            record = PromotionRecord(**data)
            session.add(record)

        await _bootstrap_strategy_candidates(session)

    logger.info("seed_complete", strategies=len(strategies), promotions=len(records))


async def _bootstrap_strategy_candidates(session: AsyncSession) -> None:
    """Mirror each active strategy into ``strategies.strategy_candidates``.

    The mutator reads parent rows from ``strategy_candidates`` (it can
    only mutate something already present there). The promoter advances
    candidates through the lifecycle stages. Active operator-curated
    strategies live in ``strategies.strategies`` only — without this
    mirror, the autonomous loop has no entry point.

    Idempotent: skips strategies already mirrored, so re-running ``seed``
    after the first run is safe.
    """
    await session.execute(
        text(
            """
            INSERT INTO strategies.strategy_candidates (
                parent_strategy_id, candidate_strategy_id, name, family,
                version_major, version_minor, version_patch,
                description, parameters, parameter_bounds, symbols,
                intervals, regime_compatibility,
                stage, proposed_by, proposal_rationale
            )
            SELECT
                NULL,
                s.strategy_id, s.name, s.family,
                s.version_major, s.version_minor, s.version_patch,
                s.description, s.parameters, s.parameter_bounds, s.symbols,
                s.intervals, s.regime_compatibility,
                'approved', 'seed',
                'bootstrap from strategies.strategies for autonomous loop'
            FROM strategies.strategies s
            WHERE s.is_active = TRUE
              AND s.strategy_id NOT IN (
                  SELECT candidate_strategy_id FROM strategies.strategy_candidates
              )
            """
        )
    )


if __name__ == "__main__":
    asyncio.run(seed())
