// Payload shapes behind the Overview page, as the gateway serves them
// (GET /api/v1/dashboard/overview and GET /api/v1/system/health).

/** A downstream service that failed; the gateway puts this in its slot. */
export interface DownstreamError {
  readonly error: string;
  readonly url?: string;
}

export function isDownstreamError(value: unknown): value is DownstreamError {
  return typeof value === 'object' && value !== null && 'error' in value;
}

/** portfolio-state GET /portfolio/balance */
export interface PortfolioBalance {
  readonly environment: string;
  readonly total_equity: number;
  readonly available_balance: number;
  readonly margin_used: number;
  readonly unrealized_pnl: number;
  readonly realized_pnl_today: number;
  readonly peak_equity: number;
  readonly updated_at: string;
}

/** portfolio-state GET /portfolio/positions (one row) */
export interface PositionDto {
  readonly id: string;
  readonly environment: string;
  readonly symbol: string;
  readonly strategy_id: string;
  readonly side: string;
  readonly quantity: number;
  readonly avg_entry_price: number;
  readonly current_price: number;
  readonly unrealized_pnl: number;
  readonly realized_pnl: number;
  readonly position_type: string;
  readonly opened_at: string | null;
  readonly updated_at: string;
}

/** portfolio-state GET /portfolio/snapshots (fields the page reads) */
export interface PortfolioSnapshotDto {
  readonly total_equity: number;
  readonly snapshot_at: string;
}

export interface ServicePing {
  readonly service: string;
  readonly status: string;
  readonly error?: string;
  /** Round trip measured by the gateway; null when the service did not answer. */
  readonly latency_ms?: number | null;
  readonly version?: string | null;
  /** When the service process started (absent on services without the shared health helper). */
  readonly started_at?: string | null;
}

/** gateway GET /system/health */
export interface SystemHealth {
  readonly status: string;
  readonly timestamp: string;
  readonly healthy_count: number;
  readonly total_count: number;
  readonly services: Readonly<Record<string, ServicePing>>;
}
