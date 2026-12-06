import { describe, expect, test } from 'vitest';
import {
  drawdownPct,
  equitySeries,
  serviceRows,
  toPositions,
} from './overview';
import type { PortfolioBalance, PositionDto, SystemHealth } from '@/types/overview';

const balance: PortfolioBalance = {
  environment: 'paper',
  total_equity: 95_000,
  available_balance: 90_000,
  margin_used: 5_000,
  unrealized_pnl: -1_200,
  realized_pnl_today: 300,
  peak_equity: 100_000,
  updated_at: '2026-12-06T12:00:00+00:00',
};

const positionDto: PositionDto = {
  id: 'p1',
  environment: 'paper',
  symbol: 'BTC-USDT',
  strategy_id: 'sma-cross',
  side: 'long',
  quantity: 0.5,
  avg_entry_price: 90_000,
  current_price: 91_000,
  unrealized_pnl: 500,
  realized_pnl: 0,
  position_type: 'directional',
  opened_at: null,
  updated_at: '2026-12-06T12:00:00+00:00',
};

describe('drawdownPct', () => {
  test('is the fall from peak as a percentage', () => {
    expect(drawdownPct(balance)).toBeCloseTo(5);
  });

  test('is zero at a new peak and when no peak is known', () => {
    expect(drawdownPct({ ...balance, total_equity: 100_000 })).toBe(0);
    expect(drawdownPct({ ...balance, peak_equity: 0 })).toBe(0);
  });
});

describe('toPositions', () => {
  test('maps the service shape to the table row', () => {
    const [row] = toPositions([positionDto]);
    expect(row).toMatchObject({
      id: 'p1',
      symbol: 'BTC-USDT',
      strategyId: 'sma-cross',
      side: 'long',
      quantity: 0.5,
      unrealizedPnl: 500,
      openedAt: '',
    });
  });

  test('an unknown side reads as flat', () => {
    const [row] = toPositions([{ ...positionDto, side: 'sideways' }]);
    expect(row?.side).toBe('flat');
  });
});

describe('equitySeries', () => {
  test('orders snapshots oldest first', () => {
    const series = equitySeries([
      { total_equity: 3, snapshot_at: '2026-12-06T12:02:00Z' },
      { total_equity: 1, snapshot_at: '2026-12-06T12:00:00Z' },
      { total_equity: 2, snapshot_at: '2026-12-06T12:01:00Z' },
    ]);
    expect(series.map((p) => p.value)).toEqual([1, 2, 3]);
  });
});

describe('serviceRows', () => {
  const health: SystemHealth = {
    status: 'degraded',
    timestamp: '2026-12-06T12:00:00Z',
    healthy_count: 2,
    total_count: 3,
    services: {
      risk_engine: { service: 'risk_engine', status: 'ok' },
      market_data: { service: 'market_data', status: 'unhealthy', error: 'refused' },
      evaluation: { service: 'evaluation', status: 'starting' },
    },
  };

  test('normalises downstream statuses for the badge', () => {
    expect(serviceRows(health)).toEqual([
      { name: 'evaluation', status: 'degraded' },
      { name: 'market_data', status: 'down' },
      { name: 'risk_engine', status: 'healthy' },
    ]);
  });
});
