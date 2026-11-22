import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { botPlansApi, chartBotsApi } from '@/api/chartBots';
import type { AdaptationMode, BotListResponse, BotPlanCatalog, BotView } from '@/types/chartBots';

const BOTS_ROOT = 'chart-bots';

/** Bots for one symbol (short poll — the executor moves state on candle close). */
export function useChartBots(symbol: string) {
  return useQuery<BotListResponse>({
    queryKey: [BOTS_ROOT, symbol],
    queryFn: () => chartBotsApi.list(symbol),
    refetchInterval: 15_000,
  });
}

/** All bots across pairs — the dedicated Bots page. */
export function useAllChartBots() {
  return useQuery<BotListResponse>({
    queryKey: [BOTS_ROOT, 'all'],
    queryFn: () => chartBotsApi.list(),
    refetchInterval: 15_000,
  });
}

/** One bot's plan, tranches and recent events (detail drawer). */
export function useChartBotDetail(botId: string | null) {
  return useQuery<BotView>({
    queryKey: [BOTS_ROOT, 'detail', botId],
    queryFn: () => chartBotsApi.get(botId as string),
    enabled: botId !== null,
    refetchInterval: botId !== null ? 15_000 : false,
  });
}

/** Templates + risk profiles + preset envelopes + backend availability. */
export function useBotPlanCatalog() {
  return useQuery<BotPlanCatalog>({
    queryKey: ['bot-plan-catalog'],
    queryFn: botPlansApi.getCatalog,
    staleTime: 5 * 60_000,
  });
}

/**
 * Lifecycle mutations for one symbol's bots. Every mutation invalidates the
 * symbol's bot list (and the detail query) so the UI reflects the new state
 * without a manual refetch.
 */
export function useChartBotActions(symbol?: string) {
  const queryClient = useQueryClient();
  void symbol; // lifecycle changes affect every bot list/detail — invalidate the whole root
  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: [BOTS_ROOT] });
  };

  const create = useMutation({
    mutationFn: chartBotsApi.create,
    onSuccess: invalidate,
  });
  const activate = useMutation({ mutationFn: chartBotsApi.activate, onSuccess: invalidate });
  const pause = useMutation({ mutationFn: chartBotsApi.pause, onSuccess: invalidate });
  const resume = useMutation({ mutationFn: chartBotsApi.resume, onSuccess: invalidate });
  const stop = useMutation({ mutationFn: chartBotsApi.stop, onSuccess: invalidate });
  const archive = useMutation({ mutationFn: chartBotsApi.archive, onSuccess: invalidate });
  const setMode = useMutation({
    mutationFn: ({ botId, mode }: { botId: string; mode: AdaptationMode }) =>
      chartBotsApi.setAdaptationMode(botId, mode),
    onSuccess: invalidate,
  });
  const approveAdaptation = useMutation({ mutationFn: chartBotsApi.approveAdaptation, onSuccess: invalidate });
  const rejectAdaptation = useMutation({ mutationFn: chartBotsApi.rejectAdaptation, onSuccess: invalidate });

  return { create, activate, pause, resume, stop, archive, setMode, approveAdaptation, rejectAdaptation };
}
