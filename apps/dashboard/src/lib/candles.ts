// Pure helpers for the Markets/Charts page: page merging, range math,
// and selectors over the coverage metadata.

import type {
  CandleDto,
  CandlesResponse,
  ChartIntent,
  ChartInterval,
  ChartPosition,
  ChartSignal,
  MarketMeta,
  PositionLineSpec,
  SeriesCoverage,
  SignalMarkerKind,
  SignalMarkerSpec,
} from '@/types/market';

// 1w is absent on purpose: it aggregates from the STORED 1d, and for crypto
// the daily series is itself derived from 1h, so a weekly bucket would read a
// sparse table and quietly answer with gaps.
export const CHART_INTERVALS: readonly ChartInterval[] = ['1m', '5m', '15m', '30m', '1h', '4h', '1d'];

export const INTERVAL_SECONDS: Record<ChartInterval, number> = {
  '1m': 60,
  '5m': 300,
  '15m': 900,
  '30m': 1800,
  '1h': 3600,
  '4h': 14400,
  '1d': 86400,
  '1w': 604800,
};

export const PAGE_LIMIT = 600;

// Hard ceiling on how many bars an explicit date range may request —
// beyond this the UI asks for a coarser interval instead of hammering
// the API with dozens of pages.
export const MAX_RANGE_BARS = 20000;

/**
 * Flatten useInfiniteQuery pages (newest page first, candles ascending
 * within each page) into one ascending, deduplicated series.
 */
export function mergeCandlePages(pages: readonly CandlesResponse[]): CandleDto[] {
  const ascending = [...pages].reverse().flatMap((page) => page.candles);
  return ascending.filter((candle, i) => i === 0 || candle.t > ascending[i - 1].t);
}

/** Approximate number of bars a [from, to] range spans at an interval. */
export function estimateBars(fromSec: number, toSec: number, interval: ChartInterval): number {
  return Math.max(0, Math.ceil((toSec - fromSec) / INTERVAL_SECONDS[interval]));
}

/** Venues trading NYSE sessions (equities lane); everything else is 24/7. */
export const EQUITY_EXCHANGES: readonly string[] = ['alpaca'];

/** Borsa Istanbul. Its own constant rather than a member of EQUITY_EXCHANGES,
 *  which means "trades NYSE sessions" — BIST does not, and the session badge
 *  and staleness rules read that set. */
export const BIST_EXCHANGE = 'bist';

export function isBistExchange(exchange: string): boolean {
  return exchange === BIST_EXCHANGE;
}

/**
 * Overlays that need data BIST does not have.
 *
 * The source publishes close-only history, so a back-filled bar is written
 * flat (open = high = low = close) with zero volume. ATR then measures a true
 * range of zero and VWAP divides by nothing — both would draw a confident line
 * from data that is not there. Offered again the day the source starts giving
 * intraday ranges, and not before.
 */
export const BIST_UNAVAILABLE_OVERLAYS: readonly string[] = ['atr', 'vwap'];

export function isEquityExchange(exchange: string): boolean {
  return EQUITY_EXCHANGES.includes(exchange);
}

/** Equities ingest 1h + native 1d only (roadmap E1/E2.3) — no finer bars.
 *  1w aggregates from that stored 1d, so it is real here too. */
const EQUITY_INTERVALS: readonly ChartInterval[] = ['1h', '1d', '1w'];

/** BIST stores session hours and daily closes; 1w aggregates from the daily.
 *  Nothing finer than an hour exists at the source. */
const BIST_INTERVALS: readonly ChartInterval[] = ['1h', '1d', '1w'];

/** Chart intervals that actually have data for a venue. */
export function intervalsFor(exchange: string): readonly ChartInterval[] {
  if (isBistExchange(exchange)) return BIST_INTERVALS;
  return isEquityExchange(exchange) ? EQUITY_INTERVALS : CHART_INTERVALS;
}

const EXCHANGE_LABELS: Record<string, string> = {
  binance: 'Binance · Perp',
  binance_spot: 'Binance · Spot',
  'binance-testnet': 'Binance · Testnet',
  alpaca: 'Alpaca · US Equities',
  bist: 'Borsa Istanbul',
};

/** Human label for the exchange picker; unknown venues pass through. */
export function exchangeLabel(exchange: string): string {
  return EXCHANGE_LABELS[exchange] ?? exchange;
}

export function availableExchanges(meta: MarketMeta): string[] {
  return [...new Set(meta.series.map((s) => s.exchange))].sort();
}

export function availableSymbols(meta: MarketMeta, exchange: string): string[] {
  return [...new Set(meta.series.filter((s) => s.exchange === exchange).map((s) => s.symbol))].sort();
}

/**
 * Coverage of the stored series backing a chart interval. Aggregated
 * intervals (15m/4h/1d) are backed by their source interval's series.
 */
export function coverageFor(
  meta: MarketMeta,
  exchange: string,
  symbol: string,
  interval: ChartInterval,
): SeriesCoverage | null {
  const info = meta.supported_intervals.find((i) => i.interval === interval);
  const storedInterval = info?.source_interval ?? interval;
  return (
    meta.series.find(
      (s) => s.exchange === exchange && s.symbol === symbol && s.interval === storedInterval,
    ) ?? null
  );
}

// ---------------------------------------------------------------------------
// Live updates (Phase 2) — the gateway streams closed candles for the
// stored intervals only; aggregated chart intervals subscribe to their
// source interval and roll the in-progress bucket client-side.
// ---------------------------------------------------------------------------

export type StreamInterval = '1m' | '5m' | '1h';

// 1w streams off 1h like the other aggregates. It only appears on venues
// whose 1d is stored, and those venues have no live stream at all, so the
// entry exists to satisfy the map rather than to carry traffic.
export const STREAM_SOURCE_INTERVAL: Record<ChartInterval, StreamInterval> = {
  '1m': '1m',
  '5m': '5m',
  '15m': '1m',
  '30m': '5m',
  '1h': '1h',
  '4h': '1h',
  '1d': '1h',
  '1w': '1h',
};

/**
 * Bucket start (epoch seconds) for a timestamp — must agree with the
 * server's time_bucket boundaries. All supported widths divide 86400s
 * and PostgreSQL's bucket origin is midnight-aligned, so plain modulo
 * arithmetic produces identical boundaries.
 */
export function floorBucketSec(tSec: number, interval: ChartInterval): number {
  const width = INTERVAL_SECONDS[interval];
  return tSec - (tSec % width);
}

/**
 * Roll closed source candles (ascending) into one bucket bar using the
 * same semantics as the server aggregation: first open, max high, min
 * low, last close, summed volumes/trades.
 */
export function aggregateSourceCandles(sources: readonly CandleDto[], bucketT: number): CandleDto {
  const first = sources[0];
  const last = sources[sources.length - 1];
  return sources.reduce(
    (acc, c) => ({
      ...acc,
      h: Math.max(acc.h, c.h),
      l: Math.min(acc.l, c.l),
      v: acc.v + c.v,
      qv: acc.qv + c.qv,
      n: acc.n + c.n,
    }),
    { t: bucketT, o: first.o, h: first.h, l: first.l, c: last.c, v: 0, qv: 0, n: 0 },
  );
}

/**
 * Overlay live bars onto the historical series: bars at the last
 * historical time replace it, newer bars append; stale live bars are
 * dropped. Both inputs ascending; result ascending.
 */
export function upsertLiveBars(
  historical: readonly CandleDto[],
  liveBars: readonly CandleDto[],
): CandleDto[] {
  if (liveBars.length === 0) return [...historical];
  const lastHistoricalT = historical.length > 0 ? historical[historical.length - 1].t : -Infinity;
  const fresh = liveBars.filter((bar) => bar.t >= lastHistoricalT);
  if (fresh.length === 0) return [...historical];
  const firstLiveT = fresh[0].t;
  return [...historical.filter((bar) => bar.t < firstLiveT), ...fresh];
}

// ---------------------------------------------------------------------------
// Strategy signal overlays
// ---------------------------------------------------------------------------

/**
 * Map executed orders to chart marker specs. Marker times are bucketed
 * to the chart interval so they land on existing bars. Fills (incl.
 * partial) become buy/sell markers; risk/exchange rejections show as
 * their own kind; cancelled and still-pending orders are dropped.
 */
/**
 * Map intent verdicts to chart markers. Only rejections are drawn —
 * approved intents become orders and are already covered by the signal
 * overlay's fill markers; rejections are the trades the risk gate
 * blocked, which never appear anywhere else on the chart.
 */
export function intentsToMarkers(
  intents: readonly ChartIntent[],
  interval: ChartInterval,
): SignalMarkerSpec[] {
  return intents
    .filter((intent) => intent.verdict === 'rejected')
    .map((intent) => ({
      t: floorBucketSec(intent.t, interval),
      kind: 'intent_rejected' as const,
      order_id: intent.intent_id ?? `intent-${intent.t}`,
    }))
    .sort((a, b) => a.t - b.t);
}

/** Combine marker sets into one time-sorted list (lightweight-charts requires it). */
export function mergeMarkerSpecs(
  ...sets: readonly (readonly SignalMarkerSpec[])[]
): SignalMarkerSpec[] {
  return sets.flat().sort((a, b) => a.t - b.t);
}

/** Map open positions to entry-price line specs for the chart. */
export function positionsToLines(positions: readonly ChartPosition[]): PositionLineSpec[] {
  return positions.map((position) => ({
    price: position.avg_entry_price,
    side: position.side,
    label: `${position.side.toUpperCase()} ${position.quantity} ${position.strategy_id}`,
  }));
}

export function signalsToMarkers(
  signals: readonly ChartSignal[],
  interval: ChartInterval,
): SignalMarkerSpec[] {
  const kindOf = (signal: ChartSignal): SignalMarkerKind | null => {
    if (signal.status === 'rejected') return 'rejected';
    if (signal.status === 'filled' || signal.status === 'partial') return signal.side;
    return null;
  };
  return signals
    .flatMap((signal) => {
      const kind = kindOf(signal);
      if (kind === null) return [];
      return [{ t: floorBucketSec(signal.t, interval), kind, order_id: signal.order_id }];
    })
    .sort((a, b) => a.t - b.t);
}
