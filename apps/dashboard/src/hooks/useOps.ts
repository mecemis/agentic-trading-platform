import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { opsApi } from '@/api/ops';
import type {
  BackfillJob,
  BacktestJob,
  CreateBackfillBody,
  CreateBacktestBody,
} from '@/types/ops';

const ACTIVE_BACKFILL = new Set(['queued', 'running', 'paused']);
const ACTIVE_BACKTEST = new Set(['queued', 'running']);
const POLL_MS = 2500;

// --- candle backfill --------------------------------------------------------

export function useSymbolValidation(symbol: string, marketType: string, enabled: boolean) {
  return useQuery({
    queryKey: ['ops-validate-symbol', symbol, marketType],
    queryFn: () => opsApi.validateSymbol(symbol, marketType),
    enabled: enabled && symbol.length > 0,
    staleTime: 60 * 60 * 1000,
  });
}

export interface CoverageParams {
  readonly symbol: string;
  readonly interval: string;
  readonly exchange?: string;
  readonly market_type?: string;
  readonly mode?: string;
  readonly from?: string;
  readonly to?: string;
}

export function useCoverage(params: CoverageParams, enabled: boolean) {
  return useQuery({
    queryKey: ['ops-coverage', params],
    queryFn: () => opsApi.coverage(params),
    enabled: enabled && params.symbol.length > 0 && params.interval.length > 0,
    staleTime: 30 * 1000,
  });
}

export function useCreateBackfill() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateBackfillBody) => opsApi.createBackfill(body),
    onSuccess: (result) => {
      if (!result.dry_run) void qc.invalidateQueries({ queryKey: ['ops-backfills'] });
    },
  });
}

export function useBackfillJobs(status?: string) {
  return useQuery({
    queryKey: ['ops-backfills', status ?? null],
    queryFn: () => opsApi.listBackfills(status),
    refetchInterval: (query) => {
      const jobs = query.state.data?.jobs ?? [];
      return jobs.some((j: BackfillJob) => ACTIVE_BACKFILL.has(j.status)) ? POLL_MS : false;
    },
  });
}

export function useBackfillJob(jobId: string | null) {
  return useQuery({
    queryKey: ['ops-backfill', jobId],
    queryFn: () => opsApi.getBackfill(jobId as string),
    enabled: jobId !== null,
    refetchInterval: (query) =>
      query.state.data && ACTIVE_BACKFILL.has(query.state.data.status) ? POLL_MS : false,
  });
}

export function useCancelBackfill() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) => opsApi.cancelBackfill(jobId),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['ops-backfills'] }),
  });
}

// --- backtest ---------------------------------------------------------------

export function useStrategyCatalog() {
  return useQuery({
    queryKey: ['ops-catalog'],
    queryFn: opsApi.catalog,
    staleTime: 5 * 60 * 1000,
  });
}

export function useCreateBacktest() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateBacktestBody) => opsApi.createBacktest(body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['ops-backtests'] }),
  });
}

export function useBacktestJobs(params?: { status?: string; strategy?: string; symbol?: string }) {
  return useQuery({
    queryKey: ['ops-backtests', params ?? null],
    queryFn: () => opsApi.listBacktests(params),
    refetchInterval: (query) => {
      const jobs = query.state.data?.jobs ?? [];
      return jobs.some((j: BacktestJob) => ACTIVE_BACKTEST.has(j.status)) ? POLL_MS : false;
    },
  });
}

export function useBacktestJob(jobId: string | null) {
  return useQuery({
    queryKey: ['ops-backtest', jobId],
    queryFn: () => opsApi.getBacktest(jobId as string),
    enabled: jobId !== null,
    refetchInterval: (query) =>
      query.state.data && ACTIVE_BACKTEST.has(query.state.data.status) ? POLL_MS : false,
  });
}

/** Completed runs for the Evaluation page; refreshed slowly since runs finish rarely. */
export const EVALUATION_RUN_LIMIT = 100;
const EVALUATION_POLL_MS = 30_000;

export function useBacktestRunSummaries() {
  return useQuery({
    queryKey: ['ops-backtest-results', EVALUATION_RUN_LIMIT],
    queryFn: () => opsApi.listBacktestResults(EVALUATION_RUN_LIMIT),
    refetchInterval: EVALUATION_POLL_MS,
  });
}

export function useBacktestResult(jobId: string | null, enabled: boolean) {
  return useQuery({
    queryKey: ['ops-backtest-result', jobId],
    queryFn: () => opsApi.getBacktestResult(jobId as string),
    enabled: enabled && jobId !== null,
    staleTime: Infinity,
    retry: false,
  });
}

export function useCancelBacktest() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) => opsApi.cancelBacktest(jobId),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['ops-backtests'] }),
  });
}

export function useCompareBacktests(jobIds: readonly string[]) {
  return useQuery({
    queryKey: ['ops-backtest-compare', [...jobIds].sort()],
    queryFn: () => opsApi.compareBacktests(jobIds),
    enabled: jobIds.length >= 2 && jobIds.length <= 3,
    staleTime: 30 * 1000,
  });
}
