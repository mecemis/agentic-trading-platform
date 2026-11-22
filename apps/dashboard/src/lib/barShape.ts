// Giving close-only bars a body, so a venue that publishes one price per bar
// still draws as candles.
//
// Borsa Istanbul's history publishes a close and nothing else. Drawn as-is that
// is open = high = low = close — a dash. The body is recoverable without a new
// source, because consecutive closes ARE a price move: a bar that runs from the
// previous close to this one is the standard close-to-close bar, and it is a
// real measurement of what the price did over that period.
//
// What stays absent is the intrabar range. High and low sit at the body's
// extremes because the source never published where the price went inside the
// bar, and widening them to guess would invent the one number a reader would
// trust. That is also why ATR and VWAP remain disabled for this venue: the
// bodies are real, the wicks are simply not there to measure.
//
// Derived at READ time, not in storage. The stored bars stay exactly what the
// source said, so indicators, bots and the levels engine keep seeing the honest
// series — and a year of history costs nothing to redraw, where rewriting it
// would mean decompressing chunks shared with the platform's live candles.

import type { CandleDto } from '@/types/market';

/** True when the bar carries nothing but a close. */
export function isCloseOnly(candle: CandleDto): boolean {
  return candle.h === candle.l && candle.v === 0;
}

/**
 * Fill each close-only bar's open from the bar before it.
 *
 * The first bar has nothing before it and keeps its flat shape — one bar at the
 * very left edge, rather than a fabricated opening move.
 *
 * Bars that already carry a range are returned untouched: this only ever adds
 * what the source omitted, and never reshapes a measured bar.
 */
export function withDerivedBodies(candles: readonly CandleDto[]): readonly CandleDto[] {
  if (candles.length === 0) return candles;
  // Nothing to do for a venue that publishes full bars — the common case, and
  // worth skipping the copy for.
  if (!candles.some(isCloseOnly)) return candles;

  const out: CandleDto[] = [];
  for (let i = 0; i < candles.length; i += 1) {
    const candle = candles[i];
    const previous = i > 0 ? candles[i - 1] : null;
    if (!isCloseOnly(candle) || previous === null) {
      out.push(candle);
      continue;
    }
    const open = previous.c;
    out.push({
      ...candle,
      o: open,
      h: Math.max(open, candle.c),
      l: Math.min(open, candle.c),
    });
  }
  return out;
}
