// V5 — the value screen's rendering rules.
//
// One rule carries the page: a missing score is a DASH, never a zero. Zero is
// the cohort mean — "exactly average" — which is a claim nobody measured, and
// the whole scoring layer is built to avoid making it. A table that renders
// 0.00 for an unscored block makes it in the last place anyone would look.

import { describe, expect, it } from 'vitest';
import { compactMoney, pct, ratio, z } from './columns';

describe('score rendering', () => {
  it('renders a missing score as a dash, not zero', () => {
    expect(z(null)).toBe('–');
    expect(pct(null)).toBe('–');
    expect(ratio(null)).toBe('–');
    expect(compactMoney(null, 'TRY')).toBe('–');
  });

  it('keeps a real zero distinguishable from a missing one', () => {
    // A block that genuinely scored at the cohort mean must not look like a
    // block that was never scored.
    expect(z(0)).toBe('+0.00');
    expect(z(null)).toBe('–');
  });

  it('signs z-scores so direction reads without a legend', () => {
    expect(z(1.234)).toBe('+1.23');
    expect(z(-0.5)).toBe('-0.50');
  });

  it('renders fractions as percentages', () => {
    expect(pct(0.0758)).toBe('7.6%');
    expect(pct(-0.011)).toBe('-1.1%');
  });

  it('compacts money into the magnitude a reader thinks in', () => {
    // BIST caps run from tens of millions to a trillion lira; one unit across
    // the whole board is unreadable.
    expect(compactMoney(1.018517e12, 'TRY')).toBe('1.02T TRY');
    expect(compactMoney(4.6697e11, 'USD')).toBe('467.0B USD');
    expect(compactMoney(3.03e8, 'USD')).toBe('303M USD');
  });

  it('does not invent a currency it was not given', () => {
    expect(compactMoney(1.5e9, null)).toBe('1.5B');
  });

  it('guards against a non-finite score', () => {
    expect(z(Number.NaN)).toBe('–');
    expect(pct(Number.POSITIVE_INFINITY)).toBe('–');
  });
});
