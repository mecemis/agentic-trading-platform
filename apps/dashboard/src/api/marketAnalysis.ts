// On-demand per-pair AI analysis for the Markets chart.
// Proxied by the api-gateway to llm-research-svc (`/api/v1/market-analysis/*`).
// Dev: vite proxies /api → http://localhost:8016 (see vite.config.ts).

import { currentLocale } from '@/i18n';
import type { AnalysisBackends } from '@/types/narrative';
import type { FuseOutlookResponse, PairAnalysisResponse } from '@/types/marketAnalysis';

const BASE = '/api/v1/market-analysis';

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (!res.ok) {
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
  return res.json() as Promise<T>;
}

export interface AnalyzePairParams {
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: string;
  readonly backend?: string;
  readonly model?: string;
}

export interface FuseParams {
  readonly symbol: string;
  /** Venue of the symbol — the server gates the symbol shape on it (AAPL vs BTC-USDT). */
  readonly exchange: string;
  readonly backend?: string;
  readonly model?: string;
  readonly technical?: object | null;
  readonly news?: object | null;
  readonly bias?: object | null;
  readonly lastClose?: number | null;
}

export const marketAnalysisApi = {
  getBackends: () => request<AnalysisBackends>('/backends'),
  analyzePair: ({ symbol, exchange, interval, backend, model }: AnalyzePairParams) =>
    request<PairAnalysisResponse>(`/${encodeURIComponent(symbol)}/analyze`, {
      method: 'POST',
      body: JSON.stringify({
        requested_by: 'operator',
        exchange,
        interval,
        language: currentLocale(),
        ...(backend !== undefined ? { backend } : {}),
        ...(model !== undefined ? { model } : {}),
      }),
    }),
  fuse: ({ symbol, exchange, backend, model, technical, news, bias, lastClose }: FuseParams) =>
    request<FuseOutlookResponse>(`/${encodeURIComponent(symbol)}/fuse`, {
      method: 'POST',
      body: JSON.stringify({
        requested_by: 'operator',
        exchange,
        language: currentLocale(),
        ...(backend !== undefined ? { backend } : {}),
        ...(model !== undefined ? { model } : {}),
        technical: technical ?? null,
        news: news ?? null,
        bias: bias ?? null,
        last_close: lastClose ?? null,
      }),
    }),
};
