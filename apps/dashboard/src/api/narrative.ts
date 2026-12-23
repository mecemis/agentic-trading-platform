// Direct client for the narrative-svc read API.
// Dev: proxied via vite (`/narrative-api` -> http://localhost:8080, see vite.config.ts).
// The `-api` suffix keeps this off the client-side `/narrative/*` routes.
// Prod: point the proxy / reverse-proxy at the narrative-svc origin.
import type { CapitalFlows, IngestStatus, NarrativeRadar, Opportunities, Portfolios } from '@/types/narrative';

const BASE = '/narrative-api';

async function get<T>(path: string): Promise<T> {
  const res = await fetch(`${BASE}${path}`, { headers: { 'Content-Type': 'application/json' } });
  if (!res.ok) {
    throw new Error(`narrative API error: ${res.status} ${res.statusText}`);
  }
  return res.json() as Promise<T>;
}

export const narrativeApi = {
  getRadar: () => get<NarrativeRadar>('/narratives'),
  getOpportunities: () => get<Opportunities>('/opportunities'),
  getPortfolios: () => get<Portfolios>('/portfolios'),
  getNarrativeTokens: (id: string) => get<Opportunities>(`/narratives/${encodeURIComponent(id)}/tokens`),
  getCapitalFlows: () => get<CapitalFlows>('/capital-flows'),
  getIngestStatus: () => get<IngestStatus>('/ingest/status'),
};
