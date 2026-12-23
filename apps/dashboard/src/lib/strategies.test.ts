import { describe, expect, test } from 'vitest';
import { combinedPnl, familyOptions, filterStrategies, stageCounts, strategyRows } from './strategies';
import type { RegistryStrategyDto } from '@/types/strategies';
import type { PortfolioAnalyticsDto } from '@/types/portfolio';

function strategy(id: string, over: Partial<RegistryStrategyDto> = {}): RegistryStrategyDto {
  return {
    id: `uuid-${id}`,
    strategy_id: id,
    name: id.toUpperCase(),
    family: 'momentum',
    version_major: 1,
    version_minor: 2,
    version_patch: 3,
    symbols: ['BTC-USDT', 'ETH-USDT'],
    intervals: ['1h'],
    current_stage: 'sandbox',
    is_active: true,
    deactivation_reason: null,
    max_allocation_pct: 10,
    ...over,
  };
}

const analytics: PortfolioAnalyticsDto = {
  gross_exposure: '0',
  net_exposure: '0',
  concentration_hhi: 0,
  asset_exposures: [],
  strategy_exposures: [
    { strategy_id: 'a', allocated_weight: 0, current_weight: 0, position_count: 1, pnl_contribution: '12.5' },
    { strategy_id: 'b', allocated_weight: 0, current_weight: 0, position_count: 1, pnl_contribution: '-2.5' },
  ],
};

describe('strategyRows', () => {
  test('maps registry items and attaches each strategy PnL contribution', () => {
    const rows = strategyRows([strategy('a'), strategy('c')], analytics);
    expect(rows[0]).toEqual({
      id: 'uuid-a',
      strategyId: 'a',
      name: 'A',
      family: 'momentum',
      version: 'v1.2.3',
      stage: 'sandbox',
      symbols: 'BTC-USDT, ETH-USDT',
      maxAllocationPct: 10,
      isActive: true,
      deactivationReason: null,
      pnl: 12.5,
      draftedBy: null,
      description: null,
      gatesSkipped: false,
    });
    expect(rows[1]?.pnl).toBeNull();
  });

  test('a strategy a model drafted names that model, never a person', () => {
    const drafted = strategy('d', { created_by: 'llm-draft:claude-cli/sonnet', description: 'buy the dip' });
    const [row] = strategyRows([drafted, strategy('h', { created_by: 'operator' })], null);
    expect(row?.draftedBy).toBe('claude-cli/sonnet');
    expect(row?.description).toBe('buy the dip');
    expect(strategyRows([strategy('h', { created_by: 'operator' })], null)[0]?.draftedBy).toBeNull();
  });

  test('a strategy started on paper without the gates is marked', () => {
    const rows = strategyRows([strategy('a'), strategy('b')], null, new Set(['b']));
    expect(rows.map((r) => r.gatesSkipped)).toEqual([false, true]);
  });

  test('without analytics no strategy has a PnL', () => {
    expect(strategyRows([strategy('a')], null)[0]?.pnl).toBeNull();
  });
});

describe('stageCounts', () => {
  test('counts every lifecycle stage, zero included', () => {
    const counts = stageCounts(
      strategyRows([strategy('a'), strategy('b', { current_stage: 'live' }), strategy('c')], null),
    );
    expect(counts.sandbox).toBe(2);
    expect(counts.live).toBe(1);
    expect(counts.proposed).toBe(0);
  });
});

describe('combinedPnl', () => {
  test('sums the strategy contributions', () => {
    expect(combinedPnl(analytics)).toBe(10);
  });
});

describe('filters', () => {
  const rows = strategyRows(
    [
      strategy('a'),
      strategy('b', { family: 'breakout', current_stage: 'live' }),
      strategy('c', { family: 'breakout' }),
    ],
    null,
  );

  test('family options come from the registry, sorted and unique', () => {
    expect(familyOptions(rows)).toEqual(['breakout', 'momentum']);
  });

  test('empty filters keep everything; set filters combine', () => {
    expect(filterStrategies(rows, { family: '', stage: '' })).toHaveLength(3);
    expect(filterStrategies(rows, { family: 'breakout', stage: '' }).map((r) => r.strategyId)).toEqual(['b', 'c']);
    expect(filterStrategies(rows, { family: 'breakout', stage: 'live' }).map((r) => r.strategyId)).toEqual(['b']);
  });
});
