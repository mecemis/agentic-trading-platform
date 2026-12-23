import { describe, expect, test } from 'vitest';
import { opportunityCounts } from './opportunityCounts';
import type { Opportunities, TokenRow } from '@/types/narrative';

const row = { id: 'x' } as TokenRow;

describe('opportunityCounts', () => {
  test('counts every scored token, not just the listed ones', () => {
    const data: Opportunities = {
      generated_at: '2026-12-23T16:00:00Z',
      n_scored: 250,
      tier_counts: { low: 9, medium: 120, high: 121 },
      tokens: [row, row],
      by_risk_tier: { low: [row], medium: [row], high: [row] },
    };

    expect(opportunityCounts(data)).toEqual({ scored: 250, listed: 2, low: 9, medium: 120, high: 121 });
  });

  test('an older payload without totals falls back to the list lengths', () => {
    const data: Opportunities = {
      generated_at: '2026-12-23T16:00:00Z',
      tokens: [row, row, row],
      by_risk_tier: { low: [row], medium: [row, row], high: [] },
    };

    expect(opportunityCounts(data)).toEqual({ scored: 3, listed: 3, low: 1, medium: 2, high: 0 });
  });
});
