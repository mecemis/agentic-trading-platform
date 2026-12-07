// Operator Market Data & Backtest Operations API — proxied by the api-gateway
// under /api/v1/ops/*. All actions are operator-only (gated in the gateway).

import type {
  BackfillJob,
  BacktestJob,
  BacktestResultResponse,
  BacktestRunSummary,
  CatalogStrategy,
  CoveragePlan,
  CreateBackfillBody,
  CreateBackfillResult,
  CreateBacktestBody,
  CreatedBacktestJob,
  SymbolValidation,
} from '@/types/ops';

const BASE_URL = '/api/v1/ops';

async function parseError(res: Response): Promise<never> {
  let detail = `${res.status} ${res.statusText}`;
  try {
    const body: unknown = await res.json();
    if (body && typeof body === 'object' && 'detail' in body) {
      detail = String((body as { detail: unknown }).detail);
    }
  } catch {
    // non-JSON error body — keep the status line
  }
  throw new Error(detail);
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(`${BASE_URL}${path}`, { headers: { 'Content-Type': 'application/json' } });
  if (!res.ok) return parseError(res);
  return res.json() as Promise<T>;
}

async function post<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${BASE_URL}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) return parseError(res);
  return res.json() as Promise<T>;
}

export const opsApi = {
  // --- candle backfill ---
  validateSymbol: (symbol: string, marketType = 'perp') =>
    get<SymbolValidation>(
      `/candles/validate-symbol?symbol=${encodeURIComponent(symbol)}&market_type=${marketType}`,
    ),
  coverage: (params: {
    symbol: string;
    interval: string;
    exchange?: string;
    market_type?: string;
    mode?: string;
    from?: string;
    to?: string;
  }) => {
    const qs = new URLSearchParams({ symbol: params.symbol, interval: params.interval });
    if (params.exchange !== undefined) qs.set('exchange', params.exchange);
    if (params.market_type !== undefined) qs.set('market_type', params.market_type);
    if (params.mode !== undefined) qs.set('mode', params.mode);
    if (params.from !== undefined) qs.set('from', params.from);
    if (params.to !== undefined) qs.set('to', params.to);
    return get<CoveragePlan>(`/candles/coverage?${qs.toString()}`);
  },
  createBackfill: (body: CreateBackfillBody) => post<CreateBackfillResult>('/candles/backfill', body),
  listBackfills: (status?: string) =>
    get<{ jobs: readonly BackfillJob[] }>(`/candles/backfill${status ? `?status=${status}` : ''}`),
  getBackfill: (jobId: string) => get<BackfillJob>(`/candles/backfill/${jobId}`),
  cancelBackfill: (jobId: string) => post<{ job_id: string; status: string }>(`/candles/backfill/${jobId}/cancel`),

  // --- backtest ---
  catalog: () => get<{ strategies: readonly CatalogStrategy[] }>('/backtest/catalog'),
  createBacktest: (body: CreateBacktestBody) => post<{ jobs: readonly CreatedBacktestJob[] }>('/backtest', body),
  listBacktests: (params?: { status?: string; strategy?: string; symbol?: string }) => {
    const qs = new URLSearchParams();
    if (params?.status) qs.set('status', params.status);
    if (params?.strategy) qs.set('strategy', params.strategy);
    if (params?.symbol) qs.set('symbol', params.symbol);
    const suffix = qs.toString();
    return get<{ jobs: readonly BacktestJob[] }>(`/backtest${suffix ? `?${suffix}` : ''}`);
  },
  listBacktestResults: (limit: number) =>
    get<{ runs: readonly BacktestRunSummary[] }>(`/backtest/results?limit=${limit}`),
  getBacktest: (jobId: string) => get<BacktestJob>(`/backtest/${jobId}`),
  getBacktestResult: (jobId: string) => get<BacktestResultResponse>(`/backtest/${jobId}/result`),
  compareBacktests: (jobIds: readonly string[]) =>
    get<{ runs: readonly unknown[] }>(`/backtest/compare?ids=${jobIds.join(',')}`),
  cancelBacktest: (jobId: string) => post<{ job_id: string; status: string }>(`/backtest/${jobId}/cancel`),
};
