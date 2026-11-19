"""Portfolio analytics computation.

Computes portfolio-level exposure, concentration, and strategy breakdown
from position and balance data. All computations use Decimal arithmetic
for financial precision.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from platform_config import get_clock
from platform_risk.portfolio import AssetExposure, PortfolioAnalytics, StrategyExposure

if TYPE_CHECKING:
    from portfolio_state_svc.models import PortfolioBalance, PortfolioPosition

_ZERO = Decimal("0")


class PortfolioAnalyticsComputer:
    """Computes portfolio-level analytics from position and balance data.

    All methods are pure functions that return new objects -- no mutation
    of input data.
    """

    def compute(
        self,
        positions: list[PortfolioPosition],
        balance: PortfolioBalance,
    ) -> PortfolioAnalytics:
        """Compute full portfolio analytics from current positions and balance.

        Metrics computed:
          - gross_exposure: sum of abs(notional) for all non-flat positions
          - net_exposure: sum of signed notional (long positive, short negative)
          - long_exposure / short_exposure: directional breakdown
          - concentration_hhi: Herfindahl-Hirschman Index of position weights
          - max_asset_weight: largest single asset weight
          - asset_exposures: per-symbol aggregation across all strategies
          - strategy_exposures: per-strategy aggregation
        """
        active = [p for p in positions if p.side != "flat" and Decimal(str(p.quantity)) > _ZERO]

        total_equity = Decimal(str(balance.total_equity))

        gross_exposure = _ZERO
        net_exposure = _ZERO
        long_exposure = _ZERO
        short_exposure = _ZERO
        notionals: list[Decimal] = []

        for pos in active:
            notional = abs(Decimal(str(pos.quantity)) * Decimal(str(pos.current_price)))
            signed_notional = self._signed_notional(pos)
            notionals.append(notional)
            gross_exposure += notional
            net_exposure += signed_notional
            if pos.side == "long":
                long_exposure += notional
            elif pos.side == "short":
                short_exposure += notional

        net_exposure_ratio = float(net_exposure / gross_exposure) if gross_exposure > _ZERO else 0.0

        concentration_hhi = self._compute_hhi(notionals, gross_exposure)
        max_asset_weight = self._compute_max_weight(notionals, gross_exposure)

        asset_exposures = self.compute_asset_exposures(active)
        strategy_exposures = self.compute_strategy_exposures(active, total_equity)

        active_strategies = len({p.strategy_id for p in active})
        hedge_positions = [p for p in active if p.position_type == "hedge"]

        return PortfolioAnalytics(
            gross_exposure=gross_exposure,
            net_exposure=net_exposure,
            long_exposure=long_exposure,
            short_exposure=short_exposure,
            net_exposure_ratio=net_exposure_ratio,
            concentration_hhi=concentration_hhi,
            max_asset_weight=max_asset_weight,
            active_strategies=active_strategies,
            active_positions=len(active),
            hedge_count=len(hedge_positions),
            hedge_ratio=(float(Decimal(len(hedge_positions)) / Decimal(len(active))) if active else 0.0),
            asset_exposures=asset_exposures,
            strategy_exposures=strategy_exposures,
            computed_at=get_clock().now(),
        )

    def compute_asset_exposures(
        self,
        positions: list[PortfolioPosition],
    ) -> list[AssetExposure]:
        """Aggregate positions by symbol across all strategies.

        Returns one AssetExposure per distinct symbol with net quantity,
        net notional, portfolio weight, and count of contributing strategies.
        """
        symbol_data: dict[str, dict[str, Any]] = {}

        for pos in positions:
            if pos.side == "flat":
                continue
            qty = Decimal(str(pos.quantity))
            price = Decimal(str(pos.current_price))
            signed_qty = qty if pos.side == "long" else -qty
            signed_notional = signed_qty * price

            if pos.symbol not in symbol_data:
                symbol_data[pos.symbol] = {
                    "net_quantity": _ZERO,
                    "net_notional": _ZERO,
                    "strategies": set(),
                }
            symbol_data[pos.symbol]["net_quantity"] += signed_qty
            symbol_data[pos.symbol]["net_notional"] += signed_notional
            symbol_data[pos.symbol]["strategies"].add(pos.strategy_id)

        total_abs_notional = sum(abs(d["net_notional"]) for d in symbol_data.values())

        result: list[AssetExposure] = []
        for symbol, data in sorted(symbol_data.items()):
            weight = float(abs(data["net_notional"]) / total_abs_notional) if total_abs_notional > _ZERO else 0.0
            result.append(
                AssetExposure(
                    symbol=symbol,
                    net_quantity=data["net_quantity"],
                    net_notional=data["net_notional"],
                    weight=min(weight, 1.0),
                    strategy_count=len(data["strategies"]),
                )
            )

        return result

    def compute_strategy_exposures(
        self,
        positions: list[PortfolioPosition],
        total_equity: Decimal,
    ) -> list[StrategyExposure]:
        """Aggregate positions by strategy.

        Returns one StrategyExposure per distinct strategy_id with
        current weight, position count, and P&L contribution.
        """
        strategy_data: dict[str, dict[str, Any]] = {}

        for pos in positions:
            if pos.side == "flat":
                continue
            notional = abs(Decimal(str(pos.quantity)) * Decimal(str(pos.current_price)))
            unrealized = Decimal(str(pos.unrealized_pnl))

            if pos.strategy_id not in strategy_data:
                strategy_data[pos.strategy_id] = {
                    "total_notional": _ZERO,
                    "pnl_contribution": _ZERO,
                    "position_count": 0,
                }
            strategy_data[pos.strategy_id]["total_notional"] += notional
            strategy_data[pos.strategy_id]["pnl_contribution"] += unrealized
            strategy_data[pos.strategy_id]["position_count"] += 1

        result: list[StrategyExposure] = []
        for strategy_id, data in sorted(strategy_data.items()):
            current_weight = float(data["total_notional"] / total_equity) if total_equity > _ZERO else 0.0
            result.append(
                StrategyExposure(
                    strategy_id=strategy_id,
                    allocated_weight=0.0,  # Filled from AllocationState separately
                    current_weight=min(current_weight, 1.0),
                    position_count=data["position_count"],
                    pnl_contribution=data["pnl_contribution"],
                )
            )

        return result

    @staticmethod
    def _signed_notional(pos: PortfolioPosition) -> Decimal:
        """Compute signed notional: positive for long, negative for short."""
        qty = Decimal(str(pos.quantity))
        price = Decimal(str(pos.current_price))
        notional = qty * price
        if pos.side == "short":
            return -notional
        return notional

    @staticmethod
    def _compute_hhi(notionals: list[Decimal], gross: Decimal) -> float:
        """Compute Herfindahl-Hirschman Index.

        HHI = sum(weight_i^2) where weight_i = abs(notional_i) / gross.
        Range: 0 (perfectly diversified) to 1 (single position).
        """
        if gross <= _ZERO or not notionals:
            return 0.0
        weights = [float(n / gross) for n in notionals]
        return sum(w * w for w in weights)

    @staticmethod
    def _compute_max_weight(notionals: list[Decimal], gross: Decimal) -> float:
        """Compute the weight of the largest single position."""
        if gross <= _ZERO or not notionals:
            return 0.0
        return float(max(notionals) / gross)
