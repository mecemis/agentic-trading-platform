import { useQuery } from '@tanstack/react-query';
import { marketOverviewApi } from '@/api/marketOverview';
import type { EquityOverview, MarketOverview } from '@/types/marketOverview';

/** Market-wide overview for the Market Pulse page (funding/breadth move slowly; poll gently). */
export function useMarketOverview() {
  return useQuery<MarketOverview>({
    queryKey: ['market-overview'],
    queryFn: marketOverviewApi.get,
    refetchInterval: 60_000,
    staleTime: 30_000,
  });
}

/** US-equity overview for the pulse Equities tab (fetched only when shown). */
export function useEquityOverview(enabled: boolean) {
  return useQuery<EquityOverview>({
    queryKey: ['market-overview-equity'],
    queryFn: marketOverviewApi.getEquity,
    refetchInterval: 60_000,
    staleTime: 30_000,
    enabled,
  });
}
