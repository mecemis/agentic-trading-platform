// News API — proxied by the api-gateway to llm-research-svc (`/news/*`).
// Dev: vite proxies /api → http://localhost:8016 (see vite.config.ts).

import { currentLocale } from '@/i18n';
import type {
  NewsAnalysisSummary,
  NewsArticleDetail,
  NewsArticlesResponse,
  NewsFeedback,
  NewsFeedbackVerdict,
} from '@/types/news';

import { NEWS_DISABLED_DETAIL, NewsDisabledError } from '@/api/newsErrors';

const BASE_URL = '/api/v1/news';

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE_URL}${path}`, {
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
    if (res.status === 503 && detail === NEWS_DISABLED_DETAIL) throw new NewsDisabledError();
    throw new Error(`news API error: ${detail}`);
  }
  return res.json() as Promise<T>;
}

export interface GetNewsArticlesParams {
  readonly symbol: string;
  readonly includeBroad: boolean;
  readonly limit?: number;
}

export const newsApi = {
  getArticles: ({ symbol, includeBroad, limit }: GetNewsArticlesParams) => {
    const qs = new URLSearchParams({ symbol, include_broad: String(includeBroad) });
    if (limit !== undefined) qs.set('limit', String(limit));
    return request<NewsArticlesResponse>(`/articles?${qs.toString()}`);
  },
  getArticle: (articleId: string) =>
    request<NewsArticleDetail>(`/articles/${encodeURIComponent(articleId)}`),
  requestAnalysis: (articleId: string, backend?: string) =>
    request<NewsAnalysisSummary>(`/articles/${encodeURIComponent(articleId)}/analyze`, {
      method: 'POST',
      body: JSON.stringify({
        requested_by: 'operator',
        language: currentLocale(),
        ...(backend !== undefined ? { backend } : {}),
      }),
    }),
  getAnalysis: (analysisId: string) =>
    request<NewsAnalysisSummary>(`/analyses/${encodeURIComponent(analysisId)}`),
  cancelAnalysis: (analysisId: string) =>
    request<NewsAnalysisSummary>(`/analyses/${encodeURIComponent(analysisId)}/cancel`, { method: 'POST' }),
  submitMappingFeedback: (articleId: string, asset: string, verdict: NewsFeedbackVerdict) =>
    request<NewsFeedback>(
      `/articles/${encodeURIComponent(articleId)}/assets/${encodeURIComponent(asset)}/feedback`,
      { method: 'POST', body: JSON.stringify({ verdict, submitted_by: 'operator' }) },
    ),
  submitAnalysisFeedback: (analysisId: string, verdict: NewsFeedbackVerdict) =>
    request<NewsFeedback>(`/analyses/${encodeURIComponent(analysisId)}/feedback`, {
      method: 'POST',
      body: JSON.stringify({ verdict, submitted_by: 'operator' }),
    }),
};
