// Payload shape behind the Risk page, as the gateway serves it
// (GET /api/v1/dashboard/risk). A part whose read failed arrives as a
// DownstreamError.
import type { DownstreamError } from '@/types/overview';
import type { LiveRiskState } from '@/types/settings';

/** risk-engine GET /risk/state */
export interface RiskStateDto extends LiveRiskState {
  readonly daily_pnl: number;
  readonly daily_loss_count: number;
  readonly current_drawdown_pct: number;
  readonly open_position_count: number;
  readonly gross_exposure: number;
  readonly net_exposure: number;
}

/** One check result, as the risk engine reports it. */
export interface RiskCheckDto {
  readonly check_name: string;
  readonly passed: boolean;
  readonly reason?: string | null;
  readonly current_value?: number | null;
  readonly threshold_value?: number | null;
}

/** The configured envelope, as set (before the operator multiplier scales it). */
export interface RiskParametersDto {
  readonly max_position_pct: number;
  readonly max_notional: number;
  readonly max_daily_loss_pct: number;
  readonly max_drawdown_pct: number;
  readonly max_concurrent_positions: number;
  readonly max_gross_exposure_pct: number;
  readonly max_net_exposure_pct: number;
  readonly stale_data_threshold_s: number;
  readonly max_per_symbol_leverage_default: number;
  readonly max_portfolio_aggregate_leverage: number;
}

/** risk-engine GET /risk/limits: the state-level checks with today's thresholds. */
export interface RiskLimitsDto {
  readonly environment: string;
  readonly global_risk_multiplier: number;
  readonly checks: readonly RiskCheckDto[];
  readonly parameters: RiskParametersDto;
}

/** Payload of a risk.evaluation.completed audit record. */
export interface RiskEvaluationPayload {
  readonly symbol?: string;
  readonly direction?: string;
  readonly strategy_id?: string;
  readonly notional_value?: string;
  readonly verdict?: string;
  readonly checks_passed?: readonly RiskCheckDto[];
  readonly checks_failed?: readonly RiskCheckDto[];
}

/** audit-svc GET /audit/events (one item, fields the page reads) */
export interface RiskEvaluationEvent {
  readonly event_id: string;
  readonly trace_id: string | null;
  readonly created_at: string;
  readonly payload: RiskEvaluationPayload;
}

export interface RiskEvaluationPage {
  readonly items: readonly RiskEvaluationEvent[];
  readonly total: number;
}

export interface DashboardRisk {
  readonly timestamp: string;
  readonly environment: string;
  readonly state: RiskStateDto | DownstreamError;
  readonly limits: RiskLimitsDto | DownstreamError;
  /** Newest first, as audit-svc returns them. */
  readonly evaluations: RiskEvaluationPage | DownstreamError;
}
