// BIST gets its own watchlist tab.
//
// Not a row inside "equity": the two trade on different clocks, in different
// currencies and on different bars — a Turkish share updates once a session
// while a US one updates hourly. Mixed into one list the lira figures would sit
// beside dollar ones with nothing saying so.

import { describe, expect, it } from 'vitest';
import { marketOf } from '@/lib/watchlistFormat';
import { isBistVenue, isEquityVenue } from '@/lib/venues';

describe('watchlist markets', () => {
  it('puts a BIST share in its own tab', () => {
    expect(marketOf({ exchange: 'bist' })).toBe('bist');
  });

  it('leaves US equities and crypto where they were', () => {
    expect(marketOf({ exchange: 'alpaca' })).toBe('equity');
    expect(marketOf({ exchange: 'binance' })).toBe('crypto');
    expect(marketOf({ exchange: 'binance_spot' })).toBe('crypto');
  });

  it('does not classify BIST as a US venue', () => {
    // EQUITY_EXCHANGES means "trades NYSE sessions"; BIST is an equity market
    // that is not a US one, and the backend draws the same distinction.
    expect(isBistVenue('bist')).toBe(true);
    expect(isEquityVenue('bist')).toBe(false);
  });
});
