import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import type { AiTask, LlmSourceInput, LlmSourcesResponse } from '@/api/client';
import type { TradingEnvironment } from '@/types/settings';

const CONTROL_STALE_MS = 30_000;
const RISK_REFETCH_MS = 15_000;
const STATUS_REFETCH_MS = 30_000;

/** Runtime AI control (enabled + backend + model) — shared by Settings and the news modal. */
export function useResearchControl() {
  return useQuery({
    queryKey: ['research-control'],
    queryFn: api.getResearchControl,
    staleTime: CONTROL_STALE_MS,
  });
}

export function useUpdateResearchControl() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { enabled?: boolean; model?: string; backend?: string }) =>
      api.setResearchControl(body),
    onSuccess: (control) => {
      queryClient.setQueryData(['research-control'], control);
      // Jobs on the general choice now run on the new one.
      void queryClient.invalidateQueries({ queryKey: ['ai-tasks'] });
    },
  });
}

/** Each AI job's own source and model, and what it runs on now. */
export function useAiTasks() {
  return useQuery({ queryKey: ['ai-tasks'], queryFn: api.getAiTasks, staleTime: CONTROL_STALE_MS });
}

export function useSetAiTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ task, backend, model }: { task: AiTask; backend: string | null; model: string | null }) =>
      api.setAiTask(task, { backend, model }),
    onSuccess: (tasks) => {
      queryClient.setQueryData(['ai-tasks'], tasks);
    },
  });
}

/** Operator-added LLM sources. A change also changes the AI source picker. */
export function useLlmSources() {
  return useQuery({ queryKey: ['llm-sources'], queryFn: api.getLlmSources, staleTime: CONTROL_STALE_MS });
}

function useSourceMutation<T extends unknown[]>(mutationFn: (...args: T) => Promise<LlmSourcesResponse>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (args: T) => mutationFn(...args),
    onSuccess: (sources) => {
      queryClient.setQueryData(['llm-sources'], sources);
      void queryClient.invalidateQueries({ queryKey: ['research-control'] });
      void queryClient.invalidateQueries({ queryKey: ['ai-tasks'] });
    },
  });
}

export function useSaveLlmSource() {
  return useSourceMutation((name: string, body: LlmSourceInput) => api.putLlmSource(name, body));
}

export function useDeleteLlmSource() {
  return useSourceMutation((name: string) => api.deleteLlmSource(name));
}

/** risk-engine guard state (maintenance / multiplier / disabled symbols) per environment. */
export function useRiskGuards(environment: TradingEnvironment) {
  return useQuery({
    queryKey: ['risk-guards', environment],
    queryFn: () => api.getDashboardOverview(environment),
    refetchInterval: RISK_REFETCH_MS,
  });
}

function useGuardMutation<T extends unknown[]>(
  mutationFn: (...args: T) => Promise<unknown>,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (args: T) => mutationFn(...args),
    onSuccess: () => {
      // Settings reads the guards from the overview, Risk and Admin from the risk view.
      void queryClient.invalidateQueries({ queryKey: ['risk-guards'] });
      void queryClient.invalidateQueries({ queryKey: ['dashboard-risk'] });
    },
  });
}

export function useSetMaintenanceMode() {
  return useGuardMutation((active: boolean, environment: string) =>
    api.setMaintenanceMode(active, environment),
  );
}

export function useActivateKillSwitch() {
  return useGuardMutation((reason: string, environment: string) => api.activateKillSwitch(reason, environment));
}

export function useDeactivateKillSwitch() {
  return useGuardMutation((environment: string) => api.deactivateKillSwitch(environment));
}

export function useSetRiskMultiplier() {
  return useGuardMutation((multiplier: number, environment: string) =>
    api.setRiskMultiplier(multiplier, environment),
  );
}

export function useDisableSymbol() {
  return useGuardMutation((symbol: string, environment: string) =>
    api.disableSymbol(symbol, environment),
  );
}

export function useEnableSymbol() {
  return useGuardMutation((symbol: string, environment: string) =>
    api.enableSymbol(symbol, environment),
  );
}

/** The operator is gateway configuration: read it once per session. */
export function useOperator() {
  return useQuery({
    queryKey: ['operator'],
    queryFn: api.getOperator,
    staleTime: Infinity,
  });
}

export function usePlatformStatus() {
  return useQuery({
    queryKey: ['platform-status'],
    queryFn: api.getPlatformStatus,
    refetchInterval: STATUS_REFETCH_MS,
  });
}
