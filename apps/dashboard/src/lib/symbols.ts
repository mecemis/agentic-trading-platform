// Symbol normalization for the chart symbol search box.
//
// App symbols use the dash form BASE-QUOTE (e.g. "BTC-USDT"); Binance uses the
// concatenated form ("BTCUSDT"), which the backend derives via to_binance_symbol.
// Users may type any of "ldo", "LDOUSDT", "ldo/usdt", "LDO-USDT" — all of which
// resolve to "LDO-USDT" so the chart + backfill panel can pick it up.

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
 * Normalize free-form user input into the BASE-QUOTE pair form.
 *
 * Returns null when there is no usable symbol (empty or separators only).
 * ``exchange`` is accepted for call-site symmetry; every venue uses pairs.
 */
export function normalizeSymbol(raw: string, exchange?: string): string | null {
  void exchange;
  return normalizeCryptoPair(raw);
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
