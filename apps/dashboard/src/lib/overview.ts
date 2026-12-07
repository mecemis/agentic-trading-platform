// Pure mapping from gateway payloads to what the Overview page renders.
import type { Position, ServiceStatus, Side, TradingEnvironment } from '@/types';
import type {
  PortfolioBalance,
  PortfolioSnapshotDto,
  PositionDto,
  SystemHealth,
} from '@/types/overview';

const HEALTHY = new Set(['ok', 'healthy']);
const DOWN = new Set(['unhealthy', 'down', 'error']);
const SIDES: ReadonlySet<string> = new Set<Side>(['long', 'short', 'flat']);

/** Fall from the equity peak, in percent; 0 when no peak is known. */
export function drawdownPct(balance: PortfolioBalance): number {
  if (balance.peak_equity <= 0) return 0;
  return Math.max(0, ((balance.peak_equity - balance.total_equity) / balance.peak_equity) * 100);
}

export function toPositions(dtos: readonly PositionDto[]): Position[] {
  return dtos.map((p) => ({
    id: p.id,
    environment: p.environment as TradingEnvironment,
    symbol: p.symbol,
    strategyId: p.strategy_id,
    side: SIDES.has(p.side) ? (p.side as Side) : 'flat',
    quantity: p.quantity,
    avgEntryPrice: p.avg_entry_price,
    currentPrice: p.current_price,
    unrealizedPnl: p.unrealized_pnl,
    realizedPnl: p.realized_pnl,
    positionType: p.position_type,
    openedAt: p.opened_at ?? '',
    updatedAt: p.updated_at,
  }));
}

/** Equity points oldest first (portfolio-state returns newest first). */
export function equitySeries(snapshots: readonly PortfolioSnapshotDto[]): { value: number }[] {
  return [...snapshots]
    .sort((a, b) => Date.parse(a.snapshot_at) - Date.parse(b.snapshot_at))
    .map((s) => ({ value: s.total_equity }));
}

export interface ServiceRow {
  readonly name: string;
  readonly status: ServiceStatus;
}

export function normaliseStatus(status: string): ServiceStatus {
  if (HEALTHY.has(status)) return 'healthy';
  if (DOWN.has(status)) return 'down';
  return 'degraded';
}

export function serviceRows(health: SystemHealth): ServiceRow[] {
  return Object.values(health.services)
    .map((s) => ({ name: s.service, status: normaliseStatus(s.status) }))
    .sort((a, b) => a.name.localeCompare(b.name));
}
