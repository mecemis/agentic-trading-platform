import { describe, expect, test } from 'vitest';
import { atrChannel, atrSeries, bollinger, ema, rsiSeries, sma, vwapDaily } from './indicators';
import type { CandleDto } from '@/types/market';

function candles(closes: readonly number[]): CandleDto[] {
  return closes.map((c, i) => ({ t: i * 60, o: c, h: c, l: c, c, v: 0, qv: 0, n: 0 }));
}

/** Candles with a fixed high/low spread around the close and unit volume. */
function spreadCandles(closes: readonly number[], spread = 1, stepSec = 60): CandleDto[] {
  return closes.map((c, i) => ({
    t: i * stepSec,
    o: c,
    h: c + spread,
    l: c - spread,
    c,
    v: 1,
    qv: 0,
    n: 0,
  }));
}

describe('sma', () => {
  test('returns empty when there is less than one full window', () => {
    expect(sma(candles([1, 2]), 3)).toEqual([]);
  });

  test('emits one point per bar starting at the period-th bar', () => {
    const out = sma(candles([2, 4, 6, 8]), 2);
    expect(out.map((p) => p.value)).toEqual([3, 5, 7]); // (2+4)/2, (4+6)/2, (6+8)/2
    expect(out[0].time).toBe(1 * 60); // aligned to the 2nd candle
  });

  test('slides the window correctly for period 3', () => {
    const out = sma(candles([1, 2, 3, 4, 5]), 3);
    expect(out.map((p) => p.value)).toEqual([2, 3, 4]);
  });
});

describe('ema', () => {
  test('returns empty when candles are fewer than the period', () => {
    expect(ema(candles([1, 2]), 3)).toEqual([]);
  });

  test('seeds from the SMA of the first period closes', () => {
    const out = ema(candles([2, 4, 6, 8]), 2);
    expect(out[0].value).toBe(3); // SMA(2,4)=3 seed
    // k = 2/3; next = 6*2/3 + 3*1/3 = 5
    expect(out[1].value).toBeCloseTo(5);
    // next = 8*2/3 + 5*1/3 ≈ 7
    expect(out[2].value).toBeCloseTo(7);
  });

  test('a flat series yields a flat EMA', () => {
    const out = ema(candles([5, 5, 5, 5, 5]), 3);
    expect(out.every((p) => p.value === 5)).toBe(true);
  });
});

describe('bollinger', () => {
  test('returns empty bands below one full window', () => {
    const out = bollinger(candles([1, 2]), 3, 2);
    expect(out.upper).toEqual([]);
    expect(out.basis).toEqual([]);
    expect(out.lower).toEqual([]);
  });

  test('flat closes collapse the bands onto the basis', () => {
    const out = bollinger(candles([5, 5, 5, 5]), 3, 2);
    expect(out.basis.map((p) => p.value)).toEqual([5, 5]);
    expect(out.upper.map((p) => p.value)).toEqual([5, 5]);
    expect(out.lower.map((p) => p.value)).toEqual([5, 5]);
  });

  test('bands are basis ± mult × population std dev', () => {
    const out = bollinger(candles([2, 4, 6]), 3, 2);
    // mean 4, population std dev of {2,4,6} = sqrt(8/3)
    const std = Math.sqrt(8 / 3);
    expect(out.basis[0].value).toBeCloseTo(4);
    expect(out.upper[0].value).toBeCloseTo(4 + 2 * std);
    expect(out.lower[0].value).toBeCloseTo(4 - 2 * std);
    expect(out.upper[0].time).toBe(2 * 60); // aligned to the 3rd candle
  });
});

describe('rsiSeries', () => {
  test('returns empty when closes are fewer than period+1', () => {
    expect(rsiSeries(candles([1, 2, 3]), 3)).toEqual([]);
  });

  test('all-gain series pins to 100 and all-loss to 0', () => {
    const rising = rsiSeries(candles([1, 2, 3, 4, 5, 6]), 3);
    expect(rising.every((p) => p.value === 100)).toBe(true);
    const falling = rsiSeries(candles([6, 5, 4, 3, 2, 1]), 3);
    expect(falling.every((p) => p.value === 0)).toBe(true);
  });

  test('flat series reads neutral 50', () => {
    const out = rsiSeries(candles([5, 5, 5, 5, 5]), 3);
    expect(out.every((p) => p.value === 50)).toBe(true);
  });

  test('emits from the period-th bar onward', () => {
    const out = rsiSeries(candles([1, 2, 3, 4, 5]), 3);
    expect(out[0].time).toBe(3 * 60);
    expect(out).toHaveLength(2);
  });
});

describe('vwapDaily', () => {
  test('tracks the cumulative typical price within a day', () => {
    // Two bars, same UTC day: typical prices 4 and 8, equal volume → VWAP 4 then 6.
    const bars: CandleDto[] = [
      { t: 0, o: 4, h: 5, l: 3, c: 4, v: 1, qv: 0, n: 0 },
      { t: 60, o: 8, h: 9, l: 7, c: 8, v: 1, qv: 0, n: 0 },
    ];
    const out = vwapDaily(bars);
    expect(out.map((p) => p.value)).toEqual([4, 6]);
  });

  test('resets the anchor at the UTC day boundary', () => {
    const bars: CandleDto[] = [
      { t: 0, o: 4, h: 5, l: 3, c: 4, v: 1, qv: 0, n: 0 },
      { t: 86_400, o: 8, h: 9, l: 7, c: 8, v: 1, qv: 0, n: 0 }, // next day
    ];
    const out = vwapDaily(bars);
    expect(out.map((p) => p.value)).toEqual([4, 8]);
  });

  test('skips points while cumulative volume is zero', () => {
    const bars: CandleDto[] = [{ t: 0, o: 4, h: 5, l: 3, c: 4, v: 0, qv: 0, n: 0 }];
    expect(vwapDaily(bars)).toEqual([]);
  });
});

describe('atrSeries / atrChannel', () => {
  test('constant-range candles yield a constant ATR equal to the range', () => {
    const out = atrSeries(spreadCandles([5, 5, 5, 5, 5], 0.5), 3);
    expect(out.every((p) => p.value === 1)).toBe(true); // high-low = 1
    expect(out[0].time).toBe(3 * 60);
  });

  test('returns empty when candles are fewer than period+1', () => {
    expect(atrSeries(spreadCandles([1, 2, 3]), 3)).toEqual([]);
  });

  test('channel wraps the EMA basis by mult × ATR where both are warm', () => {
    const bars = spreadCandles([5, 5, 5, 5, 5, 5], 0.5);
    const { upper, lower } = atrChannel(bars, 3, 3, 1.5);
    expect(upper.length).toBeGreaterThan(0);
    for (const p of upper) expect(p.value).toBeCloseTo(5 + 1.5);
    for (const p of lower) expect(p.value).toBeCloseTo(5 - 1.5);
  });
});
