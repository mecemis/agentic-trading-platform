// Symbol normalization for the chart symbol search box.
//
// App symbols use the dash form BASE-QUOTE (e.g. "BTC-USDT"); Binance uses the
// concatenated form ("BTCUSDT"), which the backend derives via to_binance_symbol.
// Users may type any of "ldo", "LDOUSDT", "ldo/usdt", "LDO-USDT" — all of which
// resolve to "LDO-USDT" so the chart + backfill panel can pick it up.
//
// US equities do not have a quote asset. Normalizing them the crypto way turned
// "IMVT" into "IMVT-USDT", which no venue lists, so the chart stayed empty and
// the backfill panel — which inherits the page symbol — could never be pointed
// at the ticker the operator actually wanted. Hence the venue argument.

import { isEquityVenue } from '@/lib/venues';

/**
 * Quote assets Binance lists, ordered longest-first so overlapping suffixes
 * resolve correctly ("USDC"/"USDT" before "USD", "FDUSD" before "USD").
 */
export const KNOWN_QUOTES: readonly string[] = [
  'FDUSD',
  'BUSD',
  'TUSD',
  'USDC',
  'USDT',
  'USD',
  'BTC',
  'ETH',
  'BNB',
  'DAI',
  'TRY',
  'EUR',
];

const DEFAULT_QUOTE = 'USDT';

/**
 * Normalize free-form user input into the symbol form the venue uses:
 * BASE-QUOTE on crypto venues, a bare ticker on equity venues.
 *
 * Returns null when there is no usable symbol (empty, separators only, or —
 * on an equity venue — characters no US ticker contains).
 */
export function normalizeSymbol(raw: string, exchange?: string): string | null {
  if (exchange !== undefined && isEquityVenue(exchange)) return normalizeEquityTicker(raw);
  return normalizeCryptoPair(raw);
}

/**
 * US tickers are letters and digits, no quote asset. Dotted class shares
 * ("BRK.B") are deliberately excluded: a dot breaks NATS candle-subject
 * tokenization, so the ingester drops them too — offering one here would only
 * produce a symbol the platform then refuses to carry.
 *
 * Anything outside that shape is rejected rather than coerced. A silently
 * mangled ticker is exactly what caused this bug.
 */
function normalizeEquityTicker(raw: string): string | null {
  const cleaned = raw.trim().toUpperCase().replace(/[\s/_:]+/g, '');
  if (cleaned === '') return null;
  return /^[A-Z0-9]{1,6}$/.test(cleaned) ? cleaned : null;
}

function normalizeCryptoPair(raw: string): string | null {
  // Strip whitespace and alternative separators, keep the dash.
  const cleaned = raw.trim().toUpperCase().replace(/[\s/_:]+/g, '');
  if (cleaned === '') return null;

  if (cleaned.includes('-')) {
    const [base, quote] = cleaned.split('-');
    if (base === '' || quote === undefined || quote === '') return null;
    return `${base}-${quote}`;
  }

  for (const quote of KNOWN_QUOTES) {
    if (cleaned.length > quote.length && cleaned.endsWith(quote)) {
      return `${cleaned.slice(0, -quote.length)}-${quote}`;
    }
  }

  return `${cleaned}-${DEFAULT_QUOTE}`;
}

/** Query used to filter the known-symbol list — separator- and case-insensitive. */
export function symbolSearchKey(raw: string): string {
  return raw.trim().toUpperCase().replace(/[\s/_:-]+/g, '');
}
