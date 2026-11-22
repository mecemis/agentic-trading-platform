// Watchlist API — proxied by the api-gateway to market-data-svc.
// Dev: vite proxies /api → http://localhost:8016 (see vite.config.ts).

import type { AddWatchlistResponse, WatchlistResponse } from '@/types/watchlist';

const BASE_URL = '/api/v1/watchlist';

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
    throw new Error(`watchlist API error: ${detail}`);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return res.json() as Promise<T>;
}

export const watchlistApi = {
  list: () => request<WatchlistResponse>(''),
  add: (symbol: string, exchange = 'binance', note?: string) =>
    request<AddWatchlistResponse>('', {
      method: 'POST',
      body: JSON.stringify({ symbol, exchange, note: note?.trim() || null }),
    }),
  refresh: (entryId: string) =>
    request<{ entry: WatchlistResponse['entries'][number] }>(
      `/${encodeURIComponent(entryId)}/refresh`,
      { method: 'POST' },
    ),
  updateNote: (entryId: string, note: string | null) =>
    request<{ entry: WatchlistResponse['entries'][number] }>(`/${encodeURIComponent(entryId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ note: note?.trim() || null }),
    }),
  remove: (entryId: string) =>
    request<void>(`/${encodeURIComponent(entryId)}`, { method: 'DELETE' }),
};
