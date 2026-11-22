// US-equity sector intelligence API client — proxied by the api-gateway.

import { currentLocale } from '@/i18n';
import type {
  SectorBoard,
  SectorCompanies,
  SectorCompaniesResponse,
  SectorOutlookResponse,
} from '@/types/equitySectors';
import type { AnalysisBackends } from '@/types/narrative';

async function getJson<T>(path: string, label: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) {
    // 503 here is the normal cold-start state (the daily cycle has not rendered
    // the views yet), and its body carries the reason — so it is surfaced
    // rather than flattened into a generic failure.
    const detail = await res.text();
    throw new Error(`${label} failed: ${res.status} ${detail}`);
  }
  return res.json() as Promise<T>;
}

export const equitySectorsApi = {
  board: (): Promise<SectorBoard> => getJson('/api/v1/equity-sectors', 'equity sectors'),
  companies: (sectorKey: string): Promise<SectorCompanies> =>
    getJson(`/api/v1/equity-sectors/${encodeURIComponent(sectorKey)}`, 'sector companies'),
  backends: (): Promise<AnalysisBackends> =>
    getJson('/api/v1/equity-sector-analysis/backends', 'analysis backends'),
  analyzeOutlook: async (backend?: string): Promise<SectorOutlookResponse> => {
    const res = await fetch('/api/v1/equity-sector-analysis/outlook/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // `language` follows the live UI locale so the prose matches what the
      // operator is reading — the same contract as every other analysis.
      body: JSON.stringify({ requested_by: 'operator', backend: backend ?? null, language: currentLocale() }),
    });
    if (!res.ok) throw new Error(`sector outlook failed: ${res.status} ${await res.text()}`);
    return res.json() as Promise<SectorOutlookResponse>;
  },
  analyzeSector: async (sectorKey: string, backend?: string): Promise<SectorCompaniesResponse> => {
    const res = await fetch(`/api/v1/equity-sector-analysis/${encodeURIComponent(sectorKey)}/analyze`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ requested_by: 'operator', backend: backend ?? null, language: currentLocale() }),
    });
    if (!res.ok) throw new Error(`sector companies analysis failed: ${res.status} ${await res.text()}`);
    return res.json() as Promise<SectorCompaniesResponse>;
  },
};
