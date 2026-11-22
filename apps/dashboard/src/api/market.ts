// Market chart API — proxied by the api-gateway to market-data-svc.
// Dev: vite proxies /api → http://localhost:8016 (see vite.config.ts).

import type {
  CandlesResponse,
  ChartInterval,
  IntentsResponse,
  LevelsResponse,
  MarketMeta,
  MarketSessionState,
  PositionsResponse,
  SignalEnvironment,
  SignalsResponse,
} from '@/types/market';

const BASE_URL = '/api/v1/market';

export interface GetCandlesParams {
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: ChartInterval;
  readonly from?: string; // ISO 8601 UTC, inclusive
  readonly to?: string; // ISO 8601 UTC, exclusive
  readonly limit?: number;
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(`${BASE_URL}${path}`, {
    headers: { 'Content-Type': 'application/json' },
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
    throw new Error(`market API error: ${detail}`);
  }
  return res.json() as Promise<T>;
}

export interface GetSignalsParams {
  readonly symbol: string;
  readonly environment: SignalEnvironment;
  readonly from?: string;
  readonly to?: string;
  readonly limit?: number;
}

export const marketApi = {
  getCandles: (params: GetCandlesParams) => {
    const qs = new URLSearchParams({
      symbol: params.symbol,
      exchange: params.exchange,
      interval: params.interval,
    });
    if (params.from !== undefined) qs.set('from', params.from);
    if (params.to !== undefined) qs.set('to', params.to);
    if (params.limit !== undefined) qs.set('limit', String(params.limit));
    return get<CandlesResponse>(`/candles?${qs.toString()}`);
  },
  getMeta: () => get<MarketMeta>('/meta'),
  getSession: (exchange: string) =>
    get<MarketSessionState>(`/session?exchange=${encodeURIComponent(exchange)}`),
  getLevels: (params: {
    symbol: string;
    exchange: string;
    interval: ChartInterval;
    lookback?: number;
  }) => {
    const qs = new URLSearchParams({
      symbol: params.symbol,
      exchange: params.exchange,
      interval: params.interval,
    });
    if (params.lookback !== undefined) qs.set('lookback', String(params.lookback));
    return get<LevelsResponse>(`/levels?${qs.toString()}`);
  },
  getSignals: (params: GetSignalsParams) => {
    const qs = new URLSearchParams({
      symbol: params.symbol,
      environment: params.environment,
    });
    if (params.from !== undefined) qs.set('from', params.from);
    if (params.to !== undefined) qs.set('to', params.to);
    if (params.limit !== undefined) qs.set('limit', String(params.limit));
    return get<SignalsResponse>(`/signals?${qs.toString()}`);
  },
  getPositions: (params: { symbol: string; environment: SignalEnvironment }) => {
    const qs = new URLSearchParams({ symbol: params.symbol, environment: params.environment });
    return get<PositionsResponse>(`/positions?${qs.toString()}`);
  },
  getIntents: (params: {
    symbol: string;
    environment: SignalEnvironment;
    verdict?: 'approved' | 'rejected';
    from?: string;
    limit?: number;
  }) => {
    const qs = new URLSearchParams({ symbol: params.symbol, environment: params.environment });
    if (params.verdict !== undefined) qs.set('verdict', params.verdict);
    if (params.from !== undefined) qs.set('from', params.from);
    if (params.limit !== undefined) qs.set('limit', String(params.limit));
    return get<IntentsResponse>(`/intents?${qs.toString()}`);
  },
};
