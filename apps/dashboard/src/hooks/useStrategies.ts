import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import type { GateStep, GateValues, NewStrategyInput } from '@/api/client';

const TEMPLATES_STALE_MS = 10 * 60 * 1000;

/** The families a strategy can be created from; they change only with a release. */
export function useStrategyTemplates() {
  return useQuery({
    queryKey: ['strategy-templates'],
    queryFn: api.getStrategyTemplates,
    staleTime: TEMPLATES_STALE_MS,
  });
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

/** A strategy's promotion stage and evidence, from promotion-svc. */
export function usePromotionState(strategyId: string) {
  return useQuery({ queryKey: ['strategy-promotion', strategyId], queryFn: () => api.getPromotion(strategyId) });
}

const RUNNER_REFRESH_MS = 60 * 1000;

/** The paper runner's recent decisions for an approved strategy; it decides once per closed bar. */
export function useRunnerDecisions(strategyId: string) {
  return useQuery({
    queryKey: ['strategy-runner', strategyId],
    queryFn: () => api.getRunnerDecisions(strategyId),
    refetchInterval: RUNNER_REFRESH_MS,
  });
}

interface PromotionStep {
  readonly jobId: string;
  /** Set only for the approval step. */
  readonly note?: string;
}

/** Advance (or, with a note, approve) a strategy on a backtest run; promotion-svc runs the gates. */
export function usePromoteStrategy(strategyId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ jobId, note }: PromotionStep) =>
      note === undefined ? api.advanceStrategy(strategyId, jobId) : api.approveStrategy(strategyId, jobId, note),
    onSuccess: (next) => {
      queryClient.setQueryData(['strategy-promotion', strategyId], next);
      void queryClient.invalidateQueries({ queryKey: ['dashboard-strategies'] });
    },
  });
}

/** Retire a strategy for good: the paper runner stops deciding for it; an open position stays. */
export function useRetireStrategy(strategyId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api.retireStrategy(strategyId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['strategy-promotion', strategyId] });
      void queryClient.invalidateQueries({ queryKey: ['dashboard-strategies'] });
    },
  });
}

/** Pause (``active``) or resume a strategy; paused, its exits keep running and it opens nothing. */
export function useToggleStrategy(strategyId: string, active: boolean) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => (active ? api.pauseStrategy(strategyId) : api.resumeStrategy(strategyId)),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['strategy-promotion', strategyId] });
      void queryClient.invalidateQueries({ queryKey: ['dashboard-strategies'] });
    },
  });
}

/** Start a strategy on paper without the promotion gates; promotion-svc records that it did. */
export function useSkipGates(strategyId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (note: string | undefined) => api.skipGates(strategyId, note),
    onSuccess: (next) => {
      queryClient.setQueryData(['strategy-promotion', strategyId], next);
      void queryClient.invalidateQueries({ queryKey: ['dashboard-strategies'] });
    },
  });
}

const GATES_KEY = ['promotion-gates'] as const;

/** Each promotion step's gate thresholds, as Settings edits them. */
export function usePromotionGates() {
  return useQuery({ queryKey: GATES_KEY, queryFn: api.getPromotionGates });
}

export function useSavePromotionGates() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ stage, values }: { readonly stage: GateStep; readonly values: GateValues }) =>
      api.savePromotionGates(stage, values),
    onSuccess: (view) => queryClient.setQueryData(GATES_KEY, view),
  });
}

export function useResetPromotionGates() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (stage: GateStep) => api.resetPromotionGates(stage),
    onSuccess: (view) => queryClient.setQueryData(GATES_KEY, view),
  });
}
