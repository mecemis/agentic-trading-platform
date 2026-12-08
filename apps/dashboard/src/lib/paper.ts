// Pure mapping from the gateway's paper payload to what the Paper Monitor renders.
import type { Position } from '@/types';
import type { PositionDto } from '@/types/overview';
import type { PaperOrderDto } from '@/types/paper';
import { toPositions } from '@/lib/overview';

export interface PaperOrderRow {
  readonly key: string;
  readonly createdAt: string | null;
  readonly symbol: string;
  readonly strategyId: string | null;
  readonly side: string;
  readonly orderType: string;
  readonly quantity: number;
  readonly filledQuantity: number;
  readonly avgFillPrice: number | null;
  readonly fee: number;
  readonly slippageBps: number | null;
  readonly latencyMs: number | null;
  readonly status: string;
}

export interface PaperStats {
  readonly openPositions: number;
  readonly unrealizedPnl: number;
  readonly filledOrders: number;
  /** Mean simulated slippage over filled orders; null without any. */
  readonly avgSlippageBps: number | null;
}

function num(value: string | null): number | null {
  if (value === null) return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/** Positions still holding size; flat rows stay in portfolio-state for history. */
export function openPaperPositions(dtos: readonly PositionDto[]): Position[] {
  return toPositions(dtos).filter((p) => p.side !== 'flat' && p.quantity > 0);
}

export function paperOrderRows(dtos: readonly PaperOrderDto[]): PaperOrderRow[] {
  return dtos.map((o) => ({
    key: o.order_id,
    createdAt: o.created_at,
    symbol: o.symbol,
    strategyId: o.strategy_id,
    side: o.side,
    orderType: o.order_type,
    quantity: num(o.quantity) ?? 0,
    filledQuantity: num(o.filled_quantity) ?? 0,
    avgFillPrice: num(o.avg_fill_price),
    fee: num(o.fee) ?? 0,
    slippageBps: num(o.slippage_bps),
    latencyMs: o.latency_ms,
    status: o.status,
  }));
}

export function paperStats(positions: readonly Position[], orders: readonly PaperOrderRow[]): PaperStats {
  const filled = orders.filter((o) => o.status === 'filled');
  const slips = filled.map((o) => o.slippageBps).filter((v): v is number => v !== null);
  return {
    openPositions: positions.length,
    unrealizedPnl: positions.reduce((sum, p) => sum + p.unrealizedPnl, 0),
    filledOrders: filled.length,
    avgSlippageBps: slips.length === 0 ? null : slips.reduce((a, b) => a + b, 0) / slips.length,
  };
}
