// BIST lane API client — proxied by the api-gateway.

import type { BistBoard, BistCoverage, BistDetail, BistWindow } from '@/types/bist';

async function getJson<T>(path: string, label: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) {
    // 503 is the normal cold-start state (the ingest cycle has not finished)
    // and its body says so, so the reason is surfaced rather than flattened.
    throw new Error(`${label} failed: ${res.status} ${await res.text()}`);
  }
  return res.json() as Promise<T>;
}

export const bistApi = {
  coverage: () => getJson<BistCoverage>('/api/v1/bist/coverage', 'BIST coverage'),
  board: (limit = 2000) => getJson<BistBoard>(`/api/v1/bist/board?limit=${limit}`, 'BIST board'),
  share: (ticker: string, window: BistWindow = '1y') =>
    getJson<BistDetail>(`/api/v1/bist/${encodeURIComponent(ticker)}?window=${window}`, 'BIST share'),
};
