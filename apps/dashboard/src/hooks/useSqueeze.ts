import { useQuery } from '@tanstack/react-query';
import { squeezeApi } from '@/api/squeeze';
import type { SqueezeDetail, SqueezeDirection, SqueezeList } from '@/types/squeeze';

/** Ranked scan. Snapshots are written hourly, so polling faster is wasted work. */
export function useSqueezeList(direction: SqueezeDirection, exchange: string) {
  return useQuery<SqueezeList>({
    queryKey: ['squeeze-list', exchange, direction],
    queryFn: () => squeezeApi.list(direction, exchange),
    refetchInterval: 300_000,
    staleTime: 120_000,
  });
}

/** Per-symbol detail, computed on read. Only fetched while the drawer is open. */
export function useSqueezeDetail(symbol: string | null, direction: SqueezeDirection, exchange: string) {
  return useQuery<SqueezeDetail>({
    queryKey: ['squeeze-detail', exchange, symbol, direction],
    queryFn: () => squeezeApi.detail(symbol as string, direction, exchange),
    enabled: Boolean(symbol),
    staleTime: 60_000,
  });
}
