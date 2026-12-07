// Pure mapping from the gateway's portfolio payload to what the Portfolio page renders.
import type { PortfolioSnapshotDto, PositionDto } from '@/types/overview';
import type { AllocationDto, PortfolioAnalyticsDto } from '@/types/portfolio';

/** A 0..1 fraction as a percentage, rounded to 2 decimals to drop float noise. */
function toPct(fraction: number): number {
  return Math.round(fraction * 10_000) / 100;
}

function oldestFirst(snapshots: readonly PortfolioSnapshotDto[]): PortfolioSnapshotDto[] {
  return [...snapshots].sort((a, b) => Date.parse(a.snapshot_at) - Date.parse(b.snapshot_at));
}

/** Fall from the running equity peak at each snapshot, in percent, oldest first. */
export function drawdownSeries(snapshots: readonly PortfolioSnapshotDto[]): { value: number }[] {
  let peak = 0;
  return oldestFirst(snapshots).map((s) => {
    peak = Math.max(peak, s.total_equity);
    const value = peak > 0 ? ((peak - s.total_equity) / peak) * 100 : 0;
    return { value };
  });
}

export interface AssetRow {
  readonly symbol: string;
  readonly netNotional: number;
  readonly weightPct: number;
  readonly strategyCount: number;
}

export function assetRows(analytics: PortfolioAnalyticsDto): AssetRow[] {
  return analytics.asset_exposures
    .map((a) => ({
      symbol: a.symbol,
      netNotional: Number(a.net_notional),
      weightPct: toPct(a.weight),
      strategyCount: a.strategy_count,
    }))
    .sort((a, b) => Math.abs(b.netNotional) - Math.abs(a.netNotional));
}

export interface StrategyExposureRow {
  readonly strategyId: string;
  readonly currentWeightPct: number;
  readonly positionCount: number;
  readonly pnlContribution: number;
}

export function strategyExposureRows(analytics: PortfolioAnalyticsDto): StrategyExposureRow[] {
  return analytics.strategy_exposures
    .map((s) => ({
      strategyId: s.strategy_id,
      currentWeightPct: toPct(s.current_weight),
      positionCount: s.position_count,
      pnlContribution: Number(s.pnl_contribution),
    }))
    .sort((a, b) => b.currentWeightPct - a.currentWeightPct);
}

export interface PnlRow {
  readonly strategyId: string;
  readonly realized: number;
  readonly unrealized: number;
  readonly total: number;
}

export function pnlByStrategy(positions: readonly PositionDto[]): PnlRow[] {
  const totals = new Map<string, { realized: number; unrealized: number }>();
  for (const p of positions) {
    const prev = totals.get(p.strategy_id) ?? { realized: 0, unrealized: 0 };
    totals.set(p.strategy_id, {
      realized: prev.realized + p.realized_pnl,
      unrealized: prev.unrealized + p.unrealized_pnl,
    });
  }
  return [...totals.entries()]
    .map(([strategyId, { realized, unrealized }]) => ({
      strategyId,
      realized,
      unrealized,
      total: realized + unrealized,
    }))
    .sort((a, b) => b.total - a.total);
}

export interface AllocationRow {
  readonly strategyId: string;
  readonly allocatedPct: number;
  readonly currentPct: number;
  readonly maxPct: number;
  /** Relative drift from the target, in percent; null when there is no target. */
  readonly driftPct: number | null;
}

export function allocationRows(allocations: readonly AllocationDto[]): AllocationRow[] {
  return allocations.map((a) => ({
    strategyId: a.strategy_id,
    allocatedPct: toPct(a.allocated_weight),
    currentPct: toPct(a.current_weight),
    maxPct: toPct(a.max_weight),
    driftPct:
      a.allocated_weight > 0
        ? ((a.current_weight - a.allocated_weight) / a.allocated_weight) * 100
        : null,
  }));
}
