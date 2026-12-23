import type { Opportunities } from '@/types/narrative';

export interface OpportunityCounts {
  /** Every token the scorer rated. */
  readonly scored: number;
  /** How many the table lists (the top of the ranking). */
  readonly listed: number;
  readonly low: number;
  readonly medium: number;
  readonly high: number;
}

/** Totals for the KPI cards; the lists in the payload stop at the top N. */
export function opportunityCounts(data: Opportunities): OpportunityCounts {
  const tier = (name: string): number => data.tier_counts?.[name] ?? (data.by_risk_tier[name] ?? []).length;
  return {
    scored: data.n_scored ?? data.tokens.length,
    listed: data.tokens.length,
    low: tier('low'),
    medium: tier('medium'),
    high: tier('high'),
  };
}
