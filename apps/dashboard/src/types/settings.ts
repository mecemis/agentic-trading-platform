// Types for the Settings page (gateway admin + dashboard-overview payloads).
import type {
  DownstreamError,
  PortfolioBalance,
  PortfolioSnapshotDto,
  PositionDto,
} from './overview';

/** risk-engine state as served inside GET /api/v1/dashboard/overview. */
export interface LiveRiskState {
  readonly environment: string;
  readonly kill_switch_active: boolean;
  readonly kill_switch_reason: string | null;
  readonly maintenance_mode: boolean;
  readonly global_risk_multiplier: number;
  readonly disabled_symbols: readonly string[];
  readonly updated_at: string;
}

export interface DashboardOverview {
  readonly timestamp: string;
  readonly environment: string;
  readonly risk_state: LiveRiskState | DownstreamError;
  readonly portfolio: PortfolioBalance | DownstreamError;
  readonly positions: readonly PositionDto[] | DownstreamError;
  readonly active_strategies: readonly unknown[] | DownstreamError;
  /** Newest first, as portfolio-state returns them. */
  readonly snapshots: readonly PortfolioSnapshotDto[] | DownstreamError;
}

export interface AdminActionResponse {
  readonly action_id: string;
  readonly action: string;
  readonly status: string;
  readonly timestamp: string;
  readonly details: Record<string, unknown>;
}

export interface PlatformServiceStatus {
  readonly service: string;
  readonly status: string;
  readonly version?: string;
  readonly error?: string;
}

export interface PlatformStatusResponse {
  readonly action: string;
  readonly status: string;
  readonly timestamp: string;
  readonly details: {
    readonly services: Readonly<Record<string, PlatformServiceStatus>>;
  };
}

export type TradingEnvironment = 'paper' | 'live';

/** Type guard: overview risk_state may be an error stub when risk-engine is down. */
export function isLiveRiskState(value: DashboardOverview['risk_state']): value is LiveRiskState {
  return typeof value === 'object' && value !== null && 'maintenance_mode' in value;
}
