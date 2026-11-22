import { describe, expect, test } from 'vitest';
import { commonStart, firstPricedDate, rebase } from './fundCompare';
import type { FundSeriesPoint } from '@/types/funds';

function point(tarih: string, fiyat: number | null): FundSeriesPoint {
  return { tarih, fiyat, endeks: null, akran_endeks: null, nakit_endeks: null, pay_adedi: null, portfoy_buyukluk: null, yatirimci_sayisi: null };
}

describe('comparing funds on one chart', () => {
  test('the common start is the latest first session, not the earliest', () => {
    // A fund that launched halfway through has no price for the first half, and
    // starting the comparison before it existed would compare two different
    // periods while looking like one comparison.
    const older = [point('2025-01-02', 10), point('2025-06-02', 12)];
    const younger = [point('2025-06-02', 5)];
    expect(commonStart([older, younger])).toBe('2025-06-02');
  });

  test('a series with no price at all makes the comparison impossible', () => {
    expect(commonStart([[point('2025-01-02', 10)], [point('2025-01-02', null)]])).toBeNull();
  });

  test('rebasing puts every fund at 100 on the same day', () => {
    const a = rebase([point('2025-01-02', 10), point('2025-06-02', 12)], '2025-01-02');
    const b = rebase([point('2025-01-02', 200), point('2025-06-02', 260)], '2025-01-02');
    expect(a[0].endeks).toBe(100);
    expect(b[0].endeks).toBe(100);
    // +20% and +30% respectively, which is the whole point of rebasing.
    expect(a[1].endeks).toBeCloseTo(120);
    expect(b[1].endeks).toBeCloseTo(130);
  });

  test('points before the common start are dropped, not extrapolated', () => {
    const out = rebase([point('2025-01-02', 10), point('2025-06-02', 12), point('2025-07-02', 15)], '2025-06-02');
    expect(out.map((p) => p.tarih)).toEqual(['2025-06-02', '2025-07-02']);
    expect(out[0].endeks).toBe(100);
  });

  test('a session the fund did not trade breaks the line rather than flattening it', () => {
    const out = rebase([point('2025-01-02', 10), point('2025-01-03', null), point('2025-01-06', 11)], '2025-01-02');
    expect(out[1].endeks).toBeNull();
    expect(out[2].endeks).toBeCloseTo(110);
  });

  test('firstPricedDate skips leading sessions with no price', () => {
    expect(firstPricedDate([point('2025-01-02', null), point('2025-01-03', 8)])).toBe('2025-01-03');
    expect(firstPricedDate([point('2025-01-02', 0)])).toBeNull();
  });
});
