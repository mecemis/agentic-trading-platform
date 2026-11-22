/**
 * Which venues are US-equity venues.
 *
 * Crypto and equities disagree about what a symbol even looks like — pairs are
 * BASE-QUOTE, tickers are bare — so nearly every symbol-shaped decision has to
 * ask this question. Keeping the answer in one place is what stops the two
 * shapes leaking into each other's paths.
 */
export const EQUITY_EXCHANGES: ReadonlySet<string> = new Set(['alpaca']);

/**
 * Venues that trade a session on a clock of their own — neither NYSE nor 24/7.
 *
 * Kept apart from EQUITY_EXCHANGES, which means "trades NYSE sessions". Borsa
 * Istanbul is an equity market and is NOT a US one: folding it in would give
 * Turkish shares the wrong session, the wrong bars and the wrong ticker shape.
 * The backend draws the same distinction (`SESSION_EXCHANGES`).
 */
export const SESSION_EXCHANGES: ReadonlySet<string> = new Set(['bist']);

export function isEquityVenue(exchange: string): boolean {
  return EQUITY_EXCHANGES.has(exchange);
}

export function isBistVenue(exchange: string): boolean {
  return SESSION_EXCHANGES.has(exchange);
}
