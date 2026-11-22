export interface FlowPosition {
  readonly symbol: string;
  readonly side: string;
  readonly quantity: number;
  readonly entry: number;
  readonly mark: number;
  readonly stop: number;
  readonly target: number;
  readonly unrealized_pnl: number;
  readonly environment: string;
}

export interface FlowStatus {
  readonly environment: 'testnet';
  readonly real_money: false;
  readonly state: 'stopped' | 'running' | 'paused' | 'halted' | 'error';
  readonly reason?: string;
  readonly capital?: number;
  readonly equity?: number;
  readonly daily_pnl?: number;
  readonly positions?: readonly FlowPosition[];
  readonly settings?: {
    readonly risk_fraction?: number;
    readonly daily_stop_fraction?: number;
    readonly hard_stop_fraction?: number;
    readonly max_leverage?: number;
    readonly max_positions?: number;
  };
  readonly feed?: Readonly<Record<string, unknown>>;
  readonly model?: Readonly<Record<string, unknown>>;
  readonly shadow?: { readonly equity?: number; readonly realized_pnl?: number; readonly trades?: number };
  readonly ready?: boolean;
  readonly credentials_configured?: boolean;
  readonly updated_at?: string;
}

export interface FlowEvent {
  readonly id: string;
  readonly timestamp: string;
  readonly environment: string;
  readonly symbol?: string;
  readonly kind: string;
  readonly message: string;
  readonly details?: Readonly<Record<string, unknown>>;
}

export interface FlowTrade {
  readonly id: string;
  readonly symbol: string;
  readonly environment: string;
  readonly side: string;
  readonly entry: number;
  readonly exit: number;
  readonly quantity: number;
  readonly net_pnl: number;
  readonly fees: number;
  readonly funding: number;
  readonly reason: string;
  readonly opened_at: string;
  readonly closed_at: string;
}

export type FlowAction = 'start' | 'pause' | 'flatten';

async function request<T>(resource: string, control = false): Promise<T> {
  const response = await fetch(`/api/v1/flow-trader/${resource}`, {
    method: control ? 'POST' : 'GET',
    headers: control ? { 'X-Flow-Action': 'testnet-control' } : undefined,
  });
  if (!response.ok) {
    let message = `Akış botu: ${response.status} ${response.statusText}`;
    try {
      const body: unknown = await response.json();
      if (body && typeof body === 'object' && 'detail' in body) message = String(body.detail);
    } catch { /* Preserve the status if the gateway did not return JSON. */ }
    throw new Error(message);
  }
  return response.json() as Promise<T>;
}

export const flowTraderApi = {
  status: () => request<FlowStatus>('status'),
  events: () => request<{ readonly items: readonly FlowEvent[] }>('events'),
  trades: () => request<{ readonly items: readonly FlowTrade[] }>('trades'),
  control: (action: FlowAction) => request<FlowStatus>(action, true),
};
