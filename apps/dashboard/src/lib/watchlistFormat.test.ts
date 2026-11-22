import { describe, expect, test } from 'vitest';
import { filterEntries, formatPct, formatPrice, pctTone, sortEntries } from './watchlistFormat';
import type { WatchlistEntry } from '@/types/watchlist';

function entry(overrides: Partial<WatchlistEntry>): WatchlistEntry {
  return {
    entry_id: 'id',
    owner: 'operator',
    symbol: 'BTC-USDT',
    exchange: 'binance',
    added_at: '2026-07-07T12:00:00+00:00',
    entry_price: 100000,
    entry_price_source: 'candle_1m',
    last_price: 100000,
    last_price_at: '2026-07-07T13:00:00+00:00',
    current_change_pct: 0,
    highest_price_since_added: 100000,
    lowest_price_since_added: 100000,
    max_gain_pct: 0,
    max_drawdown_pct: 0,
    updated_at: '2026-07-07T13:00:00+00:00',
    note: null,
    ...overrides,
  };
}

describe('pctTone', () => {
  test('positive change is positive', () => {
    expect(pctTone(5)).toBe('positive');
  });

  test('negative change is negative', () => {
    expect(pctTone(-4)).toBe('negative');
  });

  test('near-zero change is neutral in both directions', () => {
    expect(pctTone(0.02)).toBe('neutral');
    expect(pctTone(-0.02)).toBe('neutral');
    expect(pctTone(0)).toBe('neutral');
  });
});

describe('formatPct', () => {
  test('formats gains with explicit plus sign', () => {
    expect(formatPct(5)).toBe('+5.00%');
  });

  test('formats losses with minus sign', () => {
    expect(formatPct(-4)).toBe('-4.00%');
  });

  test('formats zero without sign', () => {
    expect(formatPct(0)).toBe('0.00%');
  });
});

describe('formatPrice', () => {
  test('large prices get thousands separators and 2 decimals', () => {
    expect(formatPrice(105000)).toBe('105,000.00');
  });

  test('mid prices get 4 decimals', () => {
    expect(formatPrice(3.5)).toBe('3.5000');
  });

  test('sub-dollar prices get 6 decimals', () => {
    expect(formatPrice(0.12345678)).toBe('0.123457');
  });
});

describe('sortEntries', () => {
  const entries = [
    entry({ entry_id: 'a', symbol: 'ETH-USDT', current_change_pct: 2, added_at: '2026-07-05T00:00:00Z' }),
    entry({ entry_id: 'b', symbol: 'ADA-USDT', current_change_pct: -7, added_at: '2026-07-07T00:00:00Z' }),
    entry({ entry_id: 'c', symbol: 'BTC-USDT', current_change_pct: 11, added_at: '2026-07-06T00:00:00Z' }),
  ];

  test('top_gainers sorts by change descending', () => {
    expect(sortEntries(entries, 'top_gainers').map((e) => e.entry_id)).toEqual(['c', 'a', 'b']);
  });

  test('top_losers sorts by change ascending', () => {
    expect(sortEntries(entries, 'top_losers').map((e) => e.entry_id)).toEqual(['b', 'a', 'c']);
  });

  test('newest sorts by added_at descending', () => {
    expect(sortEntries(entries, 'newest').map((e) => e.entry_id)).toEqual(['b', 'c', 'a']);
  });

  test('symbol sorts alphabetically', () => {
    expect(sortEntries(entries, 'symbol').map((e) => e.entry_id)).toEqual(['b', 'c', 'a']);
  });

  test('does not mutate the input', () => {
    const before = entries.map((e) => e.entry_id);
    sortEntries(entries, 'top_gainers');
    expect(entries.map((e) => e.entry_id)).toEqual(before);
  });
});

describe('filterEntries', () => {
  const entries = [entry({ symbol: 'BTC-USDT' }), entry({ entry_id: 'x', symbol: 'ETH-USDT' })];

  test('matches case-insensitively on substring', () => {
    expect(filterEntries(entries, 'eth').map((e) => e.symbol)).toEqual(['ETH-USDT']);
  });

  test('blank search returns everything', () => {
    expect(filterEntries(entries, '  ')).toHaveLength(2);
  });

  test('no match returns empty', () => {
    expect(filterEntries(entries, 'SOL')).toHaveLength(0);
  });
});
