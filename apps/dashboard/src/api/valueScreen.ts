// Value screen API client — proxied by the api-gateway.

import { currentLocale } from '@/i18n';
import type {
  MarketRegimeResponse,
  ValueDetailResponse,
  ValueMarket,
  ValueReadResponse,
  ValueScreenResponse,
} from '@/types/valueScreen';
import type { AnalysisBackends } from '@/types/narrative';

async function getJson<T>(path: string, label: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) {
    // 503 is the normal cold-start state (the screen has not run yet) and its
    // body says so, so the reason is surfaced rather than flattened.
    throw new Error(`${label} failed: ${res.status} ${await res.text()}`);
  }
  return res.json() as Promise<T>;
}

export const valueScreenApi = {
  screen: (market: ValueMarket, opts?: { verdict?: string; includeExcluded?: boolean; limit?: number }) => {
    const params = new URLSearchParams();
    if (opts?.verdict) params.set('verdict', opts.verdict);
    if (opts?.includeExcluded) params.set('include_excluded', 'true');
    params.set('limit', String(opts?.limit ?? 300));
    return getJson<ValueScreenResponse>(`/api/v1/value-screen/${market}?${params}`, 'value screen');
  },

  detail: (market: ValueMarket, symbol: string): Promise<ValueDetailResponse> =>
    getJson(`/api/v1/value-screen/${market}/${encodeURIComponent(symbol)}/detail`, 'value detail'),

  regime: (): Promise<MarketRegimeResponse> => getJson('/api/v1/market-regime', 'market regime'),

  backends: (): Promise<AnalysisBackends> => getJson('/api/v1/value-analysis/backends', 'value analysis backends'),

  analyze: async (market: ValueMarket, symbol: string, backend?: string): Promise<ValueReadResponse> => {
    const res = await fetch(`/api/v1/value-analysis/${market}/${encodeURIComponent(symbol)}/analyze`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // The language field must be sent: an analysis that silently ignores it
      // has bitten this platform before.
      body: JSON.stringify({ requested_by: 'operator', backend, language: currentLocale() }),
    });
    if (!res.ok) throw new Error(`value analysis failed: ${res.status} ${await res.text()}`);
    return res.json() as Promise<ValueReadResponse>;
  },
};
