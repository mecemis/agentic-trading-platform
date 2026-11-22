import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { watchlistApi } from '@/api/watchlist';

// The backend advances entries from stored candles on every list read, so
// polling the list IS the live-update mechanism (1m candles, 30s ingester
// poll → 30s here adds nothing beyond candle granularity).
const LIST_REFETCH_MS = 30_000;

export function useWatchlist() {
  return useQuery({
    queryKey: ['watchlist'],
    queryFn: watchlistApi.list,
    refetchInterval: LIST_REFETCH_MS,
  });
}

export function useAddWatchlistEntry() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      symbol,
      exchange,
      note,
    }: {
      symbol: string;
      exchange?: string;
      note?: string;
    }) => watchlistApi.add(symbol, exchange, note),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['watchlist'] });
    },
  });
}

export function useRemoveWatchlistEntry() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (entryId: string) => watchlistApi.remove(entryId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['watchlist'] });
    },
  });
}

export function useUpdateWatchlistNote() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ entryId, note }: { entryId: string; note: string | null }) =>
      watchlistApi.updateNote(entryId, note),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['watchlist'] });
    },
  });
}

export function useRefreshWatchlistEntry() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (entryId: string) => watchlistApi.refresh(entryId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['watchlist'] });
    },
  });
}
