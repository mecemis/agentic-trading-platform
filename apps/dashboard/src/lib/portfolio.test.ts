import { describe, expect, test } from 'vitest';
import {
  allocationRows,
  assetRows,
  drawdownSeries,
  pnlByStrategy,
  strategyExposureRows,
} from './portfolio';
import type { PortfolioAnalyticsDto } from '@/types/portfolio';
import type { PositionDto } from '@/types/overview';

const analytics: PortfolioAnalyticsDto = {
  gross_exposure: '15000',
  net_exposure: '5000',
  concentration_hhi: 0.5,
  asset_exposures: [
    { symbol: 'ETH-USDT', net_quantity: '-2', net_notional: '-5000', weight: 0.33, strategy_count: 1 },
    { symbol: 'BTC-USDT', net_quantity: '0.1', net_notional: '10000', weight: 0.67, strategy_count: 2 },
    { symbol: 'SOL-USDT', net_quantity: '1', net_notional: '150.5', weight: 0.01, strategy_count: 1 },
  ],
  strategy_exposures: [
    { strategy_id: 'mean-rev', allocated_weight: 0.3, current_weight: 0.2, position_count: 1, pnl_contribution: '-4' },
    { strategy_id: 'sma', allocated_weight: 0.5, current_weight: 0.6, position_count: 2, pnl_contribution: '12.5' },
  ],
};

function position(strategyId: string, realized: number, unrealized: number): PositionDto {
  return {
    id: `${strategyId}-${realized}-${unrealized}`,
    environment: 'paper',
    symbol: 'BTC-USDT',
    strategy_id: strategyId,
    side: 'long',
    quantity: 1,
    avg_entry_price: 1,
    current_price: 1,
    unrealized_pnl: unrealized,
    realized_pnl: realized,
    position_type: 'directional',
    opened_at: null,
    updated_at: '2026-12-07T12:00:00Z',
  };
}

describe('drawdownSeries', () => {
  test('is the fall from the running peak, oldest first', () => {
    const series = drawdownSeries([
      { total_equity: 99, snapshot_at: '2026-12-07T12:03:00Z' },
      { total_equity: 100, snapshot_at: '2026-12-07T12:00:00Z' },
      { total_equity: 110, snapshot_at: '2026-12-07T12:02:00Z' },
      { total_equity: 90, snapshot_at: '2026-12-07T12:01:00Z' },
    ]);
    expect(series.map((p) => p.value)).toEqual([0, 10, 0, 10]);
  });

  test('is empty without snapshots', () => {
    expect(drawdownSeries([])).toEqual([]);
  });
});

describe('assetRows', () => {
  test('parses decimal strings and puts the largest absolute exposure first', () => {
    const rows = assetRows(analytics);
    expect(rows.map((r) => r.symbol)).toEqual(['BTC-USDT', 'ETH-USDT', 'SOL-USDT']);
    expect(rows[1]).toEqual({ symbol: 'ETH-USDT', netNotional: -5000, weightPct: 33, strategyCount: 1 });
  });
});

describe('strategyExposureRows', () => {
  test('reports weights as percentages, largest current weight first', () => {
    expect(strategyExposureRows(analytics)).toEqual([
      { strategyId: 'sma', currentWeightPct: 60, positionCount: 2, pnlContribution: 12.5 },
      { strategyId: 'mean-rev', currentWeightPct: 20, positionCount: 1, pnlContribution: -4 },
    ]);
  });
});

describe('pnlByStrategy', () => {
  test('sums realized and unrealized PnL per strategy, best total first', () => {
    expect(
      pnlByStrategy([position('sma', 1, 2), position('grid', -5, 0), position('sma', 3, -1)]),
    ).toEqual([
      { strategyId: 'sma', realized: 4, unrealized: 1, total: 5 },
      { strategyId: 'grid', realized: -5, unrealized: 0, total: -5 },
    ]);
  });
});

describe('allocationRows', () => {
  test('drift is relative to the target weight', () => {
    const [row] = allocationRows([
      { strategy_id: 'sma', allocated_weight: 0.5, current_weight: 0.6, max_weight: 0.7 },
    ]);
    expect(row).toMatchObject({ strategyId: 'sma', allocatedPct: 50, currentPct: 60, maxPct: 70 });
    expect(row?.driftPct).toBeCloseTo(20);
  });

  test('drift is unknown when the target weight is zero', () => {
    const [row] = allocationRows([
      { strategy_id: 'idle', allocated_weight: 0, current_weight: 0.1, max_weight: 0.2 },
    ]);
    expect(row?.driftPct).toBeNull();
  });
});
