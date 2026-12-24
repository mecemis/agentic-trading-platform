// Multi-article news synthesis for one asset.
// Proxied by the api-gateway to llm-research-svc (`/api/v1/news/synthesis/*`).

import { currentLocale } from '@/i18n';
import type { NewsSynthesisResponse } from '@/types/newsSynthesis';

const BASE = '/api/v1/news';

export interface SynthesizeParams {
  readonly symbol: string;
  readonly windowHours: number;
  readonly maxArticles: number;
  readonly backend?: string;
  readonly model?: string;
}

export const newsSynthesisApi = {
  synthesize: async ({ symbol, windowHours, maxArticles, backend, model }: SynthesizeParams) => {
    const res = await fetch(`${BASE}/synthesis/${encodeURIComponent(symbol)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        requested_by: 'operator',
        window_hours: windowHours,
        max_articles: maxArticles,
        language: currentLocale(),
        ...(backend !== undefined ? { backend } : {}),
        ...(model !== undefined ? { model } : {}),
      }),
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
    return res.json() as Promise<NewsSynthesisResponse>;
  },
};
