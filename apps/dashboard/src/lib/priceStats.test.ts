import { describe, expect, test } from 'vitest';
import { computePriceStats, rolling24hChange } from './priceStats';
import type { CandleDto } from '@/types/market';

function candle(t: number, c: number): CandleDto {
  return { t, o: c, h: c + 1, l: c - 1, c, v: 0, qv: 0, n: 0 };
}

// Ascending daily series (one candle per day).
function daily(closes: readonly number[]): CandleDto[] {
  return closes.map((c, i) => candle(i * 86_400, c));
}

// Ascending hourly series (one candle per hour).
function hourly(closes: readonly number[]): CandleDto[] {
  return closes.map((c, i) => candle(i * 3600, c));
}

describe('computePriceStats', () => {
  test('returns null for an empty series', () => {
    expect(computePriceStats([])).toBeNull();
  });

  test('the hourly series, when newer, gives the price and the 24h range', () => {
    // Daily candles stop at yesterday (today's is still open); the hours go on.
    const days = daily([100, 110]);
    const todayStart = 2 * 86_400;
    const hours = [candle(todayStart - 3600, 108), candle(todayStart, 104), candle(todayStart + 3600, 101)];

    const stats = computePriceStats(days, hours);

    expect(stats?.lastPrice).toBe(101);
    expect(stats?.high).toBe(109);
    expect(stats?.low).toBe(100);
  });

  test('an hourly series that is not newer leaves the daily price alone', () => {
    const stats = computePriceStats(daily([100, 110]), [candle(86_400, 999)]);
    expect(stats?.lastPrice).toBe(110);
  });

  test('reports last price and latest daily high/low', () => {
    const stats = computePriceStats(daily([100, 110]));
    expect(stats?.lastPrice).toBe(110);
    expect(stats?.high).toBe(111);
    expect(stats?.low).toBe(109);
  });

  test('7D change is the newest close vs seven CALENDAR days back', () => {
    const stats = computePriceStats(daily([80, 0, 0, 0, 0, 0, 0, 100]));
    expect(stats?.changes.find((c) => c.label === '7D')?.pct).toBeCloseTo(25);
  });

  test('a session-gapped market measures the period in days, not in candles', () => {
    // A market that trades five days in seven: 260 sessions spread across a
    // full year. Counting candles would reach back seventeen months and label
    // the answer "1Y" — which is how ASELS showed +225% for a +119% year.
    const closes: CandleDto[] = [];
    let day = 0;
    for (let i = 0; i < 400; i += 1) {
      // skip two days in every seven
      if (day % 7 === 5 || day % 7 === 6) {
        day += 1;
        i -= 1;
        continue;
      }
      closes.push(candle(day * 86_400, i === 0 ? 50 : 100));
      day += 1;
    }
    const last = closes[closes.length - 1];
    // Rewrite so the close exactly one year before the last session is 200.
    const yearAgo = last.t - 365 * 86_400;
    const baseIdx = closes.findIndex((c) => c.t > yearAgo) - 1;
    closes[baseIdx] = candle(closes[baseIdx].t, 200);
    closes[closes.length - 1] = candle(last.t, 300);

    const stats = computePriceStats(closes);
    // 200 -> 300 across the actual year, not whatever 365 sessions back holds.
    expect(stats?.changes.find((c) => c.label === '1Y')?.pct).toBeCloseTo(50);
  });

  test('a gap in the series still resolves the period to the newest earlier close', () => {
    // Holidays and halts leave no candle exactly N days back; the newest one
    // at or before the cutoff is the honest base.
    const stats = computePriceStats([candle(0, 80), candle(10 * 86_400, 100)]);
    expect(stats?.changes.find((c) => c.label === '7D')?.pct).toBeCloseTo(25);
  });

  test('marks a period null when history is too short', () => {
    const stats = computePriceStats(daily([100, 110]));
    expect(stats?.changes.find((c) => c.label === '30D')?.pct).toBeNull();
    expect(stats?.changes.find((c) => c.label === '1Y')?.pct).toBeNull();
  });

  test('no longer reports a day-over-day 1D period (moved to rolling 24h)', () => {
    const stats = computePriceStats(daily([100, 110]));
    expect(stats?.changes.some((c) => c.label === '1D')).toBe(false);
  });
});

describe('rolling24hChange', () => {
  test('null when there is no candle 24h old', () => {
    expect(rolling24hChange(hourly([100, 101]))).toBeNull();
    expect(rolling24hChange([])).toBeNull();
  });

  test('newest close vs the close 24 hourly candles back', () => {
    // 25 candles: index 0 (=100) is exactly 24h before index 24 (=120) → +20%
    const closes = [100, ...Array(23).fill(0), 120];
    expect(rolling24hChange(hourly(closes))).toBeCloseTo(20);
  });

  test('uses the last candle at or before the 24h boundary when gapped', () => {
    // times: 0h=50, 1h=..., 25h=60 ; target = 25h-24h = 1h → base is 1h close
    const c = [candle(0, 50), candle(3600, 55), candle(25 * 3600, 60)];
    // target = 25*3600 - 86400 = 3600 → base = 55 → (60-55)/55
    expect(rolling24hChange(c)).toBeCloseTo(((60 - 55) / 55) * 100);
  });
});
