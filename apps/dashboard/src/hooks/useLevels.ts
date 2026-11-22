import { useQuery } from '@tanstack/react-query';
import { marketApi } from '@/api/market';
import type { ChartInterval } from '@/types/market';

/**
 * Server-computed S/R levels, zones, pivots and bias for one
 * (exchange, symbol, interval). Fetched only while a level overlay is
 * toggled on; refreshed every minute so levels track new candles without
 * being recomputed per pan/zoom.
 */
export function useLevels({
  symbol,
  exchange,
  interval,
  enabled,
}: {
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: ChartInterval;
  readonly enabled: boolean;
}) {
  return useQuery({
    queryKey: ['market-levels', exchange, symbol, interval],
    queryFn: () => marketApi.getLevels({ symbol, exchange, interval }),
    enabled: enabled && symbol.length > 0,
    staleTime: 60_000,
    refetchInterval: 60_000,
    refetchOnWindowFocus: false,
  });
}
