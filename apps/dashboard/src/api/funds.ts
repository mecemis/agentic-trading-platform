// TEFAS fund lane API client — proxied by the api-gateway.

import { currentLocale } from '@/i18n';
import type {
  AllocationProposalResponse,
  CategoryRotationResponse,
  FundBenchmarks,
  ForecastLogResponse,
  FundCoverage,
  FundDay,
  FundDetail,
  FundForecastResponse,
  FundOutlookResponse,
  FundPortfolio,
  FundRadar,
  FundWindow,
  GoalKey,
  HoldingInput,
  ModelGoalList,
  ModelPortfolio,
} from '@/types/funds';
import type { AnalysisBackends } from '@/types/narrative';

async function getJson<T>(path: string, label: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) {
    // 503 is the normal cold-start state (the ingest cycle has not run yet) and
    // its body says so, so the reason is surfaced rather than flattened into a
    // generic failure.
    throw new Error(`${label} failed: ${res.status} ${await res.text()}`);
  }
  return res.json() as Promise<T>;
}

export const fundsApi = {
  radar: (kategori?: string | null): Promise<FundRadar> =>
    getJson(
      kategori ? `/api/v1/funds/radar?kategori=${encodeURIComponent(kategori)}` : '/api/v1/funds/radar',
      'fund radar',
    ),
  benchmarks: (): Promise<FundBenchmarks> => getJson('/api/v1/funds/benchmarks', 'fund benchmarks'),
  coverage: (): Promise<FundCoverage> => getJson('/api/v1/funds/coverage', 'fund coverage'),
  detail: (fonKodu: string, window: FundWindow): Promise<FundDetail> =>
    getJson(`/api/v1/funds/${encodeURIComponent(fonKodu)}?window=${window}`, 'fund detail'),
  modelGoals: (): Promise<ModelGoalList> => getJson('/api/v1/funds/models', 'model goals'),
  model: (goal: GoalKey): Promise<ModelPortfolio> =>
    getJson(`/api/v1/funds/models/${goal}`, 'model portfolio'),
  holdings: (): Promise<FundPortfolio> => getJson('/api/v1/funds/holdings', 'fund holdings'),
  addHolding: async (input: HoldingInput): Promise<{ id: number }> => {
    const res = await fetch('/api/v1/funds/holdings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
    });
    // 422 here is "unknown fund" — a real answer the form must show, not a
    // generic failure.
    if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
    return res.json() as Promise<{ id: number }>;
  },
  removeHolding: async (id: number): Promise<void> => {
    const res = await fetch(`/api/v1/funds/holdings/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  },
  backends: (): Promise<AnalysisBackends> =>
    getJson('/api/v1/fund-analysis/backends', 'analysis backends'),
  analyzeFund: async (
    fonKodu: string,
    window: FundWindow,
    backend?: string,
    model?: string,
  ): Promise<FundOutlookResponse> => {
    const res = await fetch(`/api/v1/fund-analysis/${encodeURIComponent(fonKodu)}/analyze`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // `language` follows the live UI locale so the prose matches what the
      // operator is reading — the same contract as every other analysis.
      body: JSON.stringify({
        requested_by: 'operator',
        backend: backend ?? null,
        model: model ?? null,
        language: currentLocale(),
        window,
      }),
    });
    if (!res.ok) throw new Error(`fund analysis failed: ${res.status} ${await res.text()}`);
    return res.json() as Promise<FundOutlookResponse>;
  },
  proposeAllocation: async (
    goal: string,
    horizon: string,
    allowed: readonly string[],
    backend?: string,
  ): Promise<AllocationProposalResponse> => {
    const res = await fetch('/api/v1/fund-analysis/allocation/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        requested_by: 'operator',
        backend: backend ?? null,
        language: currentLocale(),
        goal,
        horizon,
        allowed,
      }),
    });
    if (!res.ok) throw new Error(`allocation failed: ${res.status} ${await res.text()}`);
    return res.json() as Promise<AllocationProposalResponse>;
  },
  buildCustom: async (
    weights: Record<string, number>,
    label: string,
  ): Promise<ModelPortfolio> => {
    const res = await fetch('/api/v1/funds/models/custom', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ weights, per_category: 3, label }),
    });
    if (!res.ok) throw new Error(`custom mix failed: ${res.status} ${await res.text()}`);
    return res.json() as Promise<ModelPortfolio>;
  },
  day: () => getJson<FundDay>('/api/v1/funds/day', 'fund day'),
  forecasts: async (limit = 200): Promise<ForecastLogResponse> => {
    const res = await fetch(`/api/v1/funds/forecasts?limit=${limit}`);
    if (!res.ok) throw new Error(`forecast log failed: ${res.status}`);
    return res.json() as Promise<ForecastLogResponse>;
  },
  forecast: async (backend?: string, limit = 40): Promise<FundForecastResponse> => {
    const res = await fetch('/api/v1/fund-analysis/forecast/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        requested_by: 'operator',
        backend: backend ?? null,
        language: currentLocale(),
        limit,
      }),
    });
    if (!res.ok) throw new Error(`fund forecast failed: ${res.status} ${await res.text()}`);
    return res.json() as Promise<FundForecastResponse>;
  },
  analyzeRotation: async (backend?: string): Promise<CategoryRotationResponse> => {
    const res = await fetch('/api/v1/fund-analysis/rotation/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ requested_by: 'operator', backend: backend ?? null, language: currentLocale() }),
    });
    if (!res.ok) throw new Error(`fund rotation analysis failed: ${res.status} ${await res.text()}`);
    return res.json() as Promise<CategoryRotationResponse>;
  },
};
