// Market Pulse API client — proxied by the api-gateway to market-data-svc.

import type { EquityOverview, MarketOverview } from '@/types/marketOverview';

export const marketOverviewApi = {
  get: async (): Promise<MarketOverview> => {
    const res = await fetch('/api/v1/market/overview');
    if (!res.ok) {
      throw new Error(`market overview failed: ${res.status} ${res.statusText}`);
    }
    return res.json() as Promise<MarketOverview>;
  },
  getEquity: async (): Promise<EquityOverview> => {
    const res = await fetch('/api/v1/market/overview/equity');
    if (!res.ok) {
      throw new Error(`equity overview failed: ${res.status} ${res.statusText}`);
    }
    return res.json() as Promise<EquityOverview>;
  },
};
