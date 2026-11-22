// Rolling price-change stats for the Charts header. The backend has no
// ticker/stats endpoint, so these are computed client-side: a true rolling 24h
// from hourly candles, plus 7D / 30D / 1Y day-over-day deltas from daily candles.

import type { CandleDto } from '@/types/market';

export interface PriceChange {
  readonly label: string;
  readonly pct: number | null; // null when history is too short
}

export interface PriceStats {
  readonly lastPrice: number;
  readonly high: number; // most recent daily candle high (~today)
  readonly low: number; // most recent daily candle low
  readonly changes: readonly PriceChange[];
}

const DAY_SECONDS = 86_400;

// [label, days-ago] — the newest close vs the newest close at or before
// N CALENDAR days earlier.
//
// Counting candles instead was wrong on any market with session gaps: 365
// daily candles is 365 days of crypto but about seventeen months of equities,
// which trade ~252 sessions a year. The chip said "1Y" and showed ASELS at
// +225% where the year was +119%.
const DAILY_PERIODS: readonly (readonly [string, number])[] = [
  ['7D', 7],
  ['30D', 30],
  ['1Y', 365],
];

/** Daily-derived stats: last price, latest high/low, and 7D/30D/1Y change. */
export function computePriceStats(dailyCandles: readonly CandleDto[]): PriceStats | null {
  if (dailyCandles.length === 0) return null;

  const asc = [...dailyCandles].sort((a, b) => a.t - b.t);
  const latest = asc[asc.length - 1];
  const lastPrice = latest.c;

  const changes: PriceChange[] = DAILY_PERIODS.map(([label, daysAgo]) => {
    const cutoff = latest.t - daysAgo * 86_400;
    // The newest candle at or before the cutoff. Null when the series does not
    // reach back that far — a share listed three months ago has no one-year
    // change, and showing its whole history under a "1Y" label would be a
    // different number wearing the right name.
    let base: number | null = null;
    for (let i = asc.length - 1; i >= 0; i -= 1) {
      if (asc[i].t <= cutoff) {
        base = asc[i].c;
        break;
      }
    }
    if (base === null || base === 0) return { label, pct: null };
    return { label, pct: ((lastPrice - base) / base) * 100 };
  });

  return { lastPrice, high: latest.h, low: latest.l, changes };
}

/**
 * True rolling-24h change from an hourly series: newest close vs the close of
 * the last candle at or before (newest time − 24h). Robust to gaps; null when
 * there is no candle old enough.
 */
export function rolling24hChange(hourlyCandles: readonly CandleDto[]): number | null {
  if (hourlyCandles.length === 0) return null;
  const asc = [...hourlyCandles].sort((a, b) => a.t - b.t);
  const latest = asc[asc.length - 1];
  const target = latest.t - DAY_SECONDS;

  let base: number | null = null;
  for (let i = asc.length - 1; i >= 0; i -= 1) {
    if (asc[i].t <= target) {
      base = asc[i].c;
      break;
    }
  }
  if (base === null || base === 0) return null;
  return ((latest.c - base) / base) * 100;
}
