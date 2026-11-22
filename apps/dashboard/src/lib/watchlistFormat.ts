// Pure formatting/sorting helpers for the watchlist page.

import { fmtDateShort } from '@/lib/format';
import { isBistVenue, isEquityVenue } from '@/lib/venues';
import type { PctTone, WatchlistEntry, WatchlistSort } from '@/types/watchlist';

/** Changes inside ±NEUTRAL_PCT render as neutral instead of green/red. */
export const NEUTRAL_PCT = 0.05;

export type WatchlistMarket = 'crypto' | 'equity' | 'bist';

/**
 * Which tab an entry belongs to.
 *
 * BIST is its own tab rather than a row inside "equity": the two trade on
 * different clocks, in different currencies, and on different bars — a Turkish
 * share updates once a session while a US one updates hourly. Mixed into one
 * list, the lira figures would sit next to dollar ones with nothing saying so.
 */
export function marketOf(entry: { readonly exchange: string }): WatchlistMarket {
  if (isBistVenue(entry.exchange)) return 'bist';
  return isEquityVenue(entry.exchange) ? 'equity' : 'crypto';
}

/**
 * The bar a row is actually tracked on, recovered from `entry_price_source`
 * (stored as `candle_<interval>`).
 *
 * Worth surfacing rather than hiding: only the configured mega-caps have hourly
 * equity bars, so most equity rows track daily. A row that updates once a
 * session should say so instead of looking stale.
 */
export function trackingIntervalOf(entry: { readonly entry_price_source: string }): string | null {
  const prefix = 'candle_';
  return entry.entry_price_source.startsWith(prefix)
    ? entry.entry_price_source.slice(prefix.length) || null
    : null;
}

export function pctTone(pct: number): PctTone {
  if (pct > NEUTRAL_PCT) return 'positive';
  if (pct < -NEUTRAL_PCT) return 'negative';
  return 'neutral';
}

export function formatPct(pct: number): string {
  const sign = pct > 0 ? '+' : '';
  return `${sign}${pct.toFixed(2)}%`;
}

export function formatPrice(price: number): string {
  const decimals = price >= 1000 ? 2 : price >= 1 ? 4 : 6;
  return price.toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

export function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return fmtDateShort(date); // locale-aware compact date, en-US numbers elsewhere (D3)
}

export function sortEntries(
  entries: readonly WatchlistEntry[],
  sort: WatchlistSort,
): readonly WatchlistEntry[] {
  const sorted = [...entries];
  switch (sort) {
    case 'top_gainers':
      return sorted.sort((a, b) => b.current_change_pct - a.current_change_pct);
    case 'top_losers':
      return sorted.sort((a, b) => a.current_change_pct - b.current_change_pct);
    case 'symbol':
      return sorted.sort((a, b) => a.symbol.localeCompare(b.symbol));
    case 'newest':
      return sorted.sort((a, b) => Date.parse(b.added_at) - Date.parse(a.added_at));
  }
}

export function filterEntries(
  entries: readonly WatchlistEntry[],
  search: string,
): readonly WatchlistEntry[] {
  const needle = search.trim().toUpperCase();
  if (needle === '') return entries;
  return entries.filter((entry) => entry.symbol.includes(needle));
}
