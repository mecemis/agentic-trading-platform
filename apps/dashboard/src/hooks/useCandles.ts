import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { marketApi } from '@/api/market';
import { PAGE_LIMIT } from '@/lib/candles';
import { computePriceStats, rolling24hChange } from '@/lib/priceStats';
import type { ChartInterval } from '@/types/market';

export interface CandleSeriesParams {
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: ChartInterval;
  readonly from?: string;
  readonly to?: string;
}

/**
 * Backward-paginated candle history. Page 0 is the newest window ending
 * at `to` (or now); each following page uses the server's `next_before`
 * cursor to step into older history.
 *
 * v1 is historical-only: the app-wide 10s refetchInterval is disabled
 * here on purpose — refetching would replay every loaded page.
 */
export function useCandles({ symbol, exchange, interval, from, to }: CandleSeriesParams) {
  return useInfiniteQuery({
    queryKey: ['market-candles', exchange, symbol, interval, from ?? null, to ?? null],
    queryFn: ({ pageParam }) =>
      marketApi.getCandles({
        symbol,
        exchange,
        interval,
        from,
        to: pageParam ?? to,
        limit: PAGE_LIMIT,
      }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) =>
      lastPage.has_more && lastPage.next_before !== null ? lastPage.next_before : undefined,
    staleTime: Infinity,
    refetchInterval: false,
    refetchOnWindowFocus: false,
    enabled: symbol.length > 0,
  });
}

export function useMarketMeta() {
  return useQuery({
    queryKey: ['market-meta'],
    queryFn: marketApi.getMeta,
    staleTime: 10 * 60 * 1000, // mirrors the server-side TTL cache
    refetchInterval: false,
    refetchOnWindowFocus: false,
  });
}

/**
 * Venue session state for the chip + delay badge. Only session-gapped
 * venues (equities) need it — pass enabled=false for 24/7 venues so
 * crypto charts issue no extra request. Refetches once a minute so the
 * chip flips at the open/close without a reload.
 */
export function useMarketSession(exchange: string, enabled: boolean) {
  return useQuery({
    queryKey: ['market-session', exchange],
    queryFn: () => marketApi.getSession(exchange),
    staleTime: 30 * 1000,
    refetchInterval: 60 * 1000,
    refetchOnWindowFocus: false,
    enabled,
  });
}

// ~13 months of daily candles for 7D/30D/1Y, ~26 hourly candles for rolling 24h.
const PRICE_STATS_DAYS = 400;
const PRICE_STATS_HOURS = 26;

/**
 * 24h (rolling) / 7D / 30D / 1Y price-change stats for the chart header. The
 * rolling-24h figure comes from hourly candles, the rest from daily candles
 * (one combined fetch). Refreshes every minute so the "now" figure tracks the
 * live price without a page reload.
 */
export function usePriceStats({
  symbol,
  exchange,
  enabled = true,
}: {
  readonly symbol: string;
  readonly exchange: string;
  readonly enabled?: boolean;
}) {
  return useQuery({
    queryKey: ['price-stats', exchange, symbol],
    queryFn: async () => {
      const [dailyRes, hourlyRes] = await Promise.all([
        marketApi.getCandles({ symbol, exchange, interval: '1d', limit: PRICE_STATS_DAYS }),
        marketApi.getCandles({ symbol, exchange, interval: '1h', limit: PRICE_STATS_HOURS }),
      ]);
      const base = computePriceStats(dailyRes.candles);
      if (base === null) return null;
      return {
        ...base,
        changes: [{ label: '24h', pct: rolling24hChange(hourlyRes.candles) }, ...base.changes],
      };
    },
    enabled: enabled && symbol.length > 0,
    staleTime: 60_000,
    refetchInterval: 60_000,
    refetchOnWindowFocus: false,
  });
}

export interface SignalQueryParams {
  readonly symbol: string;
  readonly environment: 'live' | 'paper';
  readonly from?: string;
  readonly enabled: boolean;
}

/**
 * Executed strategy orders for the chart overlay. Polls on the app's
 * default refetch interval so fresh fills appear without a WS channel.
 */
export function useSignals({ symbol, environment, from, enabled }: SignalQueryParams) {
  return useQuery({
    queryKey: ['market-signals', environment, symbol, from ?? null],
    queryFn: () => marketApi.getSignals({ symbol, environment, from, limit: 2000 }),
    enabled: enabled && symbol.length > 0,
    refetchInterval: 30_000,
    refetchOnWindowFocus: false,
  });
}

/**
 * Rejected intents for the chart overlay — what the risk gate blocked.
 * Fetched for the loaded candle window like signals, polled.
 */
export function useIntents({ symbol, environment, from, enabled }: SignalQueryParams) {
  return useQuery({
    queryKey: ['market-intents', environment, symbol, from ?? null],
    queryFn: () =>
      marketApi.getIntents({ symbol, environment, verdict: 'rejected', from, limit: 2000 }),
    enabled: enabled && symbol.length > 0,
    refetchInterval: 30_000,
    refetchOnWindowFocus: false,
  });
}

/** Open positions for the chart overlay (entry-price lines), polled. */
export function usePositions({
  symbol,
  environment,
  enabled,
}: {
  readonly symbol: string;
  readonly environment: 'live' | 'paper';
  readonly enabled: boolean;
}) {
  return useQuery({
    queryKey: ['market-positions', environment, symbol],
    queryFn: () => marketApi.getPositions({ symbol, environment }),
    enabled: enabled && symbol.length > 0,
    refetchInterval: 30_000,
    refetchOnWindowFocus: false,
  });
}
