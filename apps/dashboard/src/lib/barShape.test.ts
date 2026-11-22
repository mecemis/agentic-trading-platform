import { describe, expect, test } from 'vitest';
import { isCloseOnly, withDerivedBodies } from './barShape';
import type { CandleDto } from '@/types/market';

function bar(t: number, o: number, h: number, l: number, c: number, v = 0): CandleDto {
  return { t, o, h, l, c, v, qv: 0, n: 0 };
}

describe('telling a measured bar from a close-only one', () => {
  test('a bar with no range and no volume is close-only', () => {
    expect(isCloseOnly(bar(1, 10, 10, 10, 10))).toBe(true);
  });

  test('a bar with a real range is measured', () => {
    expect(isCloseOnly(bar(1, 10, 12, 9, 11))).toBe(false);
  });

  test('an unchanged price with volume is still a measurement', () => {
    // Why the test is `h > l || v > 0` and not `o !== c`: a period that traded
    // without moving is real data, and must not be treated as unpublished.
    expect(isCloseOnly(bar(1, 10, 10, 10, 10, 5_000))).toBe(false);
  });
});

describe('deriving a body from consecutive closes', () => {
  test('a close-only bar opens where the previous bar closed', () => {
    // Consecutive closes ARE a price move — the standard close-to-close bar.
    const out = withDerivedBodies([bar(1, 10, 10, 10, 10), bar(2, 12, 12, 12, 12)]);
    expect(out[1].o).toBe(10);
    expect(out[1].c).toBe(12);
    expect(out[1].h).toBe(12);
    expect(out[1].l).toBe(10);
  });

  test('a falling bar puts the high at the open and the low at the close', () => {
    const out = withDerivedBodies([bar(1, 10, 10, 10, 10), bar(2, 8, 8, 8, 8)]);
    expect(out[1].h).toBe(10);
    expect(out[1].l).toBe(8);
  });

  test('high and low stay at the body — the intrabar range was never published', () => {
    // Widening them would invent the one number a reader would trust, which is
    // also why ATR and VWAP stay disabled for this venue.
    const out = withDerivedBodies([bar(1, 10, 10, 10, 10), bar(2, 12, 12, 12, 12)]);
    expect(out[1].h).toBe(Math.max(out[1].o, out[1].c));
    expect(out[1].l).toBe(Math.min(out[1].o, out[1].c));
  });

  test('the first bar keeps its flat shape, having nothing before it', () => {
    const out = withDerivedBodies([bar(1, 10, 10, 10, 10), bar(2, 12, 12, 12, 12)]);
    expect(out[0]).toEqual(bar(1, 10, 10, 10, 10));
  });

  test('a measured bar is never reshaped', () => {
    const measured = bar(2, 11, 14, 9, 13, 500);
    const out = withDerivedBodies([bar(1, 10, 10, 10, 10), measured]);
    expect(out[1]).toBe(measured);
  });

  test('a series of full bars is returned untouched', () => {
    // The common case for every other venue; not worth copying the array.
    const full = [bar(1, 10, 12, 9, 11, 5), bar(2, 11, 13, 10, 12, 6)];
    expect(withDerivedBodies(full)).toBe(full);
  });

  test('an empty series is handled', () => {
    expect(withDerivedBodies([])).toEqual([]);
  });
});
