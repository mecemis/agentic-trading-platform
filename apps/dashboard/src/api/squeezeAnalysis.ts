// Squeeze-analysis API client — proxied by the api-gateway to llm-research-svc.

import { currentLocale } from '@/i18n';
import type { AnalysisBackends } from '@/types/narrative';
import type { SqueezeAnalysisResponse, SqueezeBatchResponse } from '@/types/squeezeAnalysis';

export const squeezeAnalysisApi = {
  backends: async (): Promise<AnalysisBackends> => {
    const res = await fetch('/api/v1/squeeze-analysis/backends');
    if (!res.ok) throw new Error(`squeeze backends failed: ${res.status}`);
    return res.json() as Promise<AnalysisBackends>;
  },
  analyze: async (
    symbol: string,
    direction: string,
    backend?: string,
    exchange = 'binance',
    model?: string,
  ): Promise<SqueezeAnalysisResponse> => {
    const res = await fetch(`/api/v1/squeeze-analysis/${encodeURIComponent(symbol)}/analyze`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // `language` follows the live UI locale so the prose matches what the
      // operator is reading (D5) — the same contract as the other analyses.
      body: JSON.stringify({
        requested_by: 'operator',
        backend: backend ?? null,
        model: model ?? null,
        exchange,
        direction,
        language: currentLocale(),
      }),
    });
    if (!res.ok) {
      const detail = await res.text();
      throw new Error(`squeeze analysis failed: ${res.status} ${detail}`);
    }
    return res.json() as Promise<SqueezeAnalysisResponse>;
  },
  batch: async (
    symbols: string[],
    direction: string,
    backend?: string,
    exchange = 'binance',
    model?: string,
  ): Promise<SqueezeBatchResponse> => {
    const res = await fetch('/api/v1/squeeze-analysis/batch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        symbols,
        requested_by: 'operator',
        backend: backend ?? null,
        model: model ?? null,
        exchange,
        direction,
        language: currentLocale(),
      }),
    });
    if (!res.ok) {
      const detail = await res.text();
      throw new Error(`squeeze batch analysis failed: ${res.status} ${detail}`);
    }
    return res.json() as Promise<SqueezeBatchResponse>;
  },
};
