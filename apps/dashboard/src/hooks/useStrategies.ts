import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import type { NewStrategyInput } from '@/api/client';

const TEMPLATES_STALE_MS = 10 * 60 * 1000;

/** The families a strategy can be created from; they change only with a release. */
export function useStrategyTemplates() {
  return useQuery({ queryKey: ['strategy-templates'], queryFn: api.getStrategyTemplates, staleTime: TEMPLATES_STALE_MS });
}

/** Create a strategy; the registry list and the backtest catalog then show it. */
export function useCreateStrategy() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: NewStrategyInput) => api.createStrategy(body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['dashboard-strategies'] });
      void queryClient.invalidateQueries({ queryKey: ['ops-catalog'] });
    },
  });
}
