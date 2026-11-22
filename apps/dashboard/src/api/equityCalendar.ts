// Earnings + ex-dividend agenda API client — proxied by the api-gateway.

import { currentLocale } from '@/i18n';
import type {
  DividendCalendar,
  EarningsCalendar,
  EarningsHistory,
  EarningsPreviewResponse,
} from '@/types/equityCalendar';
import type { AnalysisBackends } from '@/types/narrative';

async function getJson<T>(path: string, label: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`${label} failed: ${res.status} ${await res.text()}`);
  return res.json() as Promise<T>;
}

function windowQuery(from: string, to: string): string {
  return `?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`;
}

export const equityCalendarApi = {
  earnings: (from: string, to: string): Promise<EarningsCalendar> =>
    getJson(`/api/v1/equity-calendar/earnings${windowQuery(from, to)}`, 'earnings calendar'),
  dividends: (from: string, to: string): Promise<DividendCalendar> =>
    getJson(`/api/v1/equity-calendar/dividends${windowQuery(from, to)}`, 'dividend calendar'),
  history: (symbol: string): Promise<EarningsHistory> =>
    getJson(`/api/v1/equity-calendar/history/${encodeURIComponent(symbol)}`, 'earnings history'),
  backends: (): Promise<AnalysisBackends> =>
    getJson('/api/v1/earnings-analysis/backends', 'analysis backends'),
  analyze: async (symbol: string, backend?: string): Promise<EarningsPreviewResponse> => {
    const res = await fetch(`/api/v1/earnings-analysis/${encodeURIComponent(symbol)}/analyze`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // `language` follows the live UI locale so the prose matches what the
      // operator is reading — the same contract as every other analysis.
      body: JSON.stringify({ requested_by: 'operator', backend: backend ?? null, language: currentLocale() }),
    });
    if (!res.ok) throw new Error(`earnings preview failed: ${res.status} ${await res.text()}`);
    return res.json() as Promise<EarningsPreviewResponse>;
  },
};
