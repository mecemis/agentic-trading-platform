// On-demand AI analysis for the Narrative Intel → Opportunities view.
// Proxied by the api-gateway to llm-research-svc (`/api/v1/narrative-analysis/*`).
// Dev: vite proxies /api → http://localhost:8016 (see vite.config.ts).
import { currentLocale } from '@/i18n';
import type {
  AnalysisBackends,
  FlowAnalysisResponse,
  MarketAnalysisResponse,
  NarrativeAnalysisResponse,
  PortfolioAnalysisResponse,
  PortfoliosAnalysisResponse,
  RadarAnalysisResponse,
  TokenAnalysisResponse,
} from '@/types/narrative';

const BASE = '/api/v1/narrative-analysis';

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

function analyzeBody(backend?: string, model?: string): string {
  return JSON.stringify({
    requested_by: 'operator',
    language: currentLocale(),
    ...(backend !== undefined ? { backend } : {}),
    ...(model !== undefined ? { model } : {}),
  });
}

function post<T>(path: string, backend?: string, model?: string): Promise<T> {
  return request<T>(path, { method: 'POST', body: analyzeBody(backend, model) });
}

export const narrativeAnalysisApi = {
  getBackends: () => request<AnalysisBackends>('/backends'),
  analyzeMarket: (backend?: string, model?: string) =>
    post<MarketAnalysisResponse>('/opportunities/analyze', backend, model),
  analyzeToken: (tokenId: string, backend?: string, model?: string) =>
    post<TokenAnalysisResponse>(`/opportunities/${encodeURIComponent(tokenId)}/analyze`, backend, model),
  analyzeFlows: (backend?: string, model?: string) =>
    post<FlowAnalysisResponse>('/capital-flows/analyze', backend, model),
  analyzeRadar: (backend?: string, model?: string) => post<RadarAnalysisResponse>('/radar/analyze', backend, model),
  analyzeNarrative: (narrativeId: string, backend?: string, model?: string) =>
    post<NarrativeAnalysisResponse>(`/radar/${encodeURIComponent(narrativeId)}/analyze`, backend, model),
  analyzePortfolios: (backend?: string, model?: string) =>
    post<PortfoliosAnalysisResponse>('/portfolios/analyze', backend, model),
  analyzePortfolio: (template: string, backend?: string, model?: string) =>
    post<PortfolioAnalysisResponse>(`/portfolios/${encodeURIComponent(template)}/analyze`, backend, model),
};
