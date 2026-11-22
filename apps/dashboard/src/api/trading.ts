// Manual trading API — operator buy/sell, proxied by the api-gateway to
// position-sizing-agent's risk-gated manual-order endpoint.
// The order is gated by the risk engine before it can reach the exchange.

const BASE_URL = '/api/v1/trading';

export type TradeSide = 'buy' | 'sell';
export type TradeEnv = 'paper' | 'live';

export interface ManualOrderRequest {
  readonly environment: TradeEnv;
  /** Trading venue. Equity venues (`alpaca`) are session-gated to NYSE hours
   *  server-side; omit or `binance` for crypto (24/7). */
  readonly exchange: string;
  /** Canonical execution venue id (`okx-spot`, …). Takes precedence over
   *  `exchange` server-side: the picker names the venue directly, while the
   *  `exchange` label only ever mapped to one by convention. */
  readonly venue?: string;
  readonly symbol: string;
  readonly side: TradeSide;
  readonly quantity: string;
  readonly reference_price: string;
  /** Protective exits. Buy-side only — a sell closes an existing position,
   *  which already carries whatever protection it was opened with, and the
   *  server rejects the combination rather than dropping it silently.
   *  `stop_loss` / `take_profit` are absolute trigger prices; `trail_pct` is a
   *  distance behind the high-water mark in percent (2.5 = 2.5%). */
  readonly stop_loss?: string;
  readonly take_profit?: string;
  readonly trail_pct?: string;
  readonly confirm?: boolean;
}

export interface ManualOrderResult {
  readonly verdict: 'approved' | 'rejected';
  readonly intent_id: string;
  readonly symbol: string;
  readonly direction: string;
  readonly environment: string;
  readonly quantity?: string;
  readonly notional_value?: string;
  readonly reason?: string;
  readonly checks_failed?: readonly string[];
  readonly checks_passed?: readonly string[];
  /** Echoed back so the confirmation line can state the protection that was
   *  actually armed, rather than what the form happened to contain. */
  readonly stop_loss?: string | null;
  readonly take_profit?: string | null;
  readonly trail_distance_bps?: number | null;
}

async function request<T>(path: string, options: RequestInit): Promise<T> {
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
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const tradingApi = {
  manualOrder: (body: ManualOrderRequest) =>
    request<ManualOrderResult>('/manual-order', { method: 'POST', body: JSON.stringify(body) }),
};
