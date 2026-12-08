import { describe, expect, test } from 'vitest';
import { openPaperPositions, paperOrderRows, paperStats } from './paper';
import type { PaperOrderDto } from '@/types/paper';
import type { PositionDto } from '@/types/overview';

function position(overrides: Partial<PositionDto>): PositionDto {
  return {
    id: 'p1',
    environment: 'paper',
    symbol: 'BTC-USDT',
    strategy_id: 'tsmom',
    side: 'long',
    quantity: 0.1,
    avg_entry_price: 60_000,
    current_price: 61_000,
    unrealized_pnl: 100,
    realized_pnl: 0,
    position_type: 'spot',
    opened_at: '2026-12-07T10:00:00+00:00',
    updated_at: '2026-12-07T11:00:00+00:00',
    ...overrides,
  };
}

function order(overrides: Partial<PaperOrderDto>): PaperOrderDto {
  return {
    id: 1,
    order_id: 'o1',
    intent_id: 'i1',
    symbol: 'BTC-USDT',
    side: 'buy',
    order_type: 'market',
    quantity: '0.10000000',
    price: null,
    filled_quantity: '0.10000000',
    avg_fill_price: '60012.50000000',
    fee: '6.00125000',
    slippage_bps: '2.0833',
    status: 'filled',
    strategy_id: 'tsmom',
    latency_ms: 12,
    created_at: '2026-12-07T10:00:00+00:00',
    updated_at: '2026-12-07T10:00:01+00:00',
    ...overrides,
  };
}

describe('openPaperPositions', () => {
  test('keeps open rows and drops flat or empty ones', () => {
    const rows = openPaperPositions([
      position({}),
      position({ id: 'p2', side: 'flat', quantity: 0 }),
      position({ id: 'p3', side: 'short', quantity: 0 }),
    ]);
    expect(rows.map((r) => r.id)).toEqual(['p1']);
    expect(rows[0].unrealizedPnl).toBe(100);
  });
});

describe('paperOrderRows', () => {
  test('parses decimal strings and keeps missing values null', () => {
    const [row] = paperOrderRows([order({ avg_fill_price: null, slippage_bps: null, strategy_id: null, latency_ms: null })]);
    expect(row).toMatchObject({
      key: 'o1',
      symbol: 'BTC-USDT',
      side: 'buy',
      orderType: 'market',
      quantity: 0.1,
      filledQuantity: 0.1,
      avgFillPrice: null,
      fee: expect.closeTo(6.00125, 8),
      slippageBps: null,
      strategyId: null,
      latencyMs: null,
      status: 'filled',
    });
  });

  test('reads filled price and slippage', () => {
    const [row] = paperOrderRows([order({})]);
    expect(row.avgFillPrice).toBe(60_012.5);
    expect(row.slippageBps).toBeCloseTo(2.0833, 4);
  });
});

describe('paperStats', () => {
  test('sums unrealized P&L and averages slippage over filled orders only', () => {
    const positions = openPaperPositions([position({}), position({ id: 'p2', unrealized_pnl: -40 })]);
    const orders = paperOrderRows([
      order({ slippage_bps: '2' }),
      order({ order_id: 'o2', slippage_bps: '4' }),
      order({ order_id: 'o3', status: 'rejected', slippage_bps: null, filled_quantity: '0' }),
    ]);
    expect(paperStats(positions, orders)).toEqual({
      openPositions: 2,
      unrealizedPnl: 60,
      filledOrders: 2,
      avgSlippageBps: 3,
    });
  });

  test('has no average slippage without fills', () => {
    expect(paperStats([], []).avgSlippageBps).toBeNull();
  });
});
