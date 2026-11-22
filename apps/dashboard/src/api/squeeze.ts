// Squeeze Radar API client — proxied by the api-gateway to market-data-svc.
//
// `exchange` selects which scan is being read: the crypto perp universe
// (binance) or the US-equity universe (alpaca). They are separate scans with
// separate evidence, not a filter over one list.

import type { SqueezeDetail, SqueezeDirection, SqueezeList } from '@/types/squeeze';

export const squeezeApi = {
  list: async (
    direction: SqueezeDirection,
    exchange = 'binance',
    limit = 120,
  ): Promise<SqueezeList> => {
    const params = new URLSearchParams({ direction, exchange, limit: String(limit) });
    const res = await fetch(`/api/v1/market/squeeze?${params.toString()}`);
    if (!res.ok) {
      throw new Error(`squeeze list failed: ${res.status} ${res.statusText}`);
    }
    return res.json() as Promise<SqueezeList>;
  },
  detail: async (
    symbol: string,
    direction: SqueezeDirection,
    exchange = 'binance',
  ): Promise<SqueezeDetail> => {
    const params = new URLSearchParams({ direction, exchange });
    const res = await fetch(`/api/v1/market/squeeze/${encodeURIComponent(symbol)}?${params.toString()}`);
    if (!res.ok) {
      throw new Error(`squeeze detail failed: ${res.status} ${res.statusText}`);
    }
    return res.json() as Promise<SqueezeDetail>;
  },
};
