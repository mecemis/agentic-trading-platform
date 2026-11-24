import { useQuery } from '@tanstack/react-query';
import { marketOverviewApi } from '@/api/marketOverview';
import type { MarketOverview } from '@/types/marketOverview';

/** Market-wide overview for the Market Pulse page (funding/breadth move slowly; poll gently). */
export function useMarketOverview() {
  return useQuery<MarketOverview>({
    queryKey: ['market-overview'],
    queryFn: marketOverviewApi.get,
    refetchInterval: 60_000,
    staleTime: 30_000,
  });
}
