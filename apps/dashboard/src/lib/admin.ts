// Pure mapping from the gateway's risk and audit payloads to what the Admin page renders.
import type { AuditEventDto } from '@/types/audit';
import type { RiskParametersDto } from '@/types/risk';
import { fmtUsd } from '@/lib/format';

/** The dashboard trades paper only; live guards stay with Settings → Trading Guards. */
export const DASHBOARD_ENVIRONMENT = 'paper';

export interface AuditRow {
  readonly key: string;
  readonly createdAt: string;
  readonly eventType: string;
  readonly source: string;
  readonly actor: string | null;
  readonly action: string;
  readonly target: string | null;
  readonly environment: string;
  readonly traceId: string | null;
}

/** Admin events publish an empty string for "no target"; show it as absent. */
function present(value: string | null): string | null {
  return value === null || value === '' ? null : value;
}

export function auditRows(events: readonly AuditEventDto[]): AuditRow[] {
  return events.map((e) => ({
    key: e.event_id,
    createdAt: e.created_at,
    eventType: e.event_type,
    source: e.source,
    actor: present(e.actor),
    action: e.action,
    target: present(e.target),
    environment: e.environment,
    traceId: present(e.trace_id),
  }));
}

export type ParameterUnit = 'pct' | 'usd' | 'count' | 'leverage' | 'seconds';

export interface RiskParameterRow {
  readonly key: keyof RiskParametersDto;
  readonly value: number;
  readonly unit: ParameterUnit;
}

// State-level limits first (the ones the Risk page tracks), then per-intent, then leverage and data age.
const PARAMETER_UNITS: ReadonlyArray<readonly [keyof RiskParametersDto, ParameterUnit]> = [
  ['max_daily_loss_pct', 'pct'],
  ['max_drawdown_pct', 'pct'],
  ['max_concurrent_positions', 'count'],
  ['max_position_pct', 'pct'],
  ['max_notional', 'usd'],
  ['max_gross_exposure_pct', 'pct'],
  ['max_net_exposure_pct', 'pct'],
  ['max_per_symbol_leverage_default', 'leverage'],
  ['max_portfolio_aggregate_leverage', 'leverage'],
  ['stale_data_threshold_s', 'seconds'],
];

export function riskParameterRows(params: RiskParametersDto): RiskParameterRow[] {
  return PARAMETER_UNITS.map(([key, unit]) => ({ key, value: params[key], unit }));
}

/** A configured value with its unit, e.g. "15%", "$50,000.00", "20×", "60 s". */
export function fmtParameter(row: RiskParameterRow): string {
  switch (row.unit) {
    case 'pct':
      return `${row.value}%`;
    case 'usd':
      return fmtUsd(row.value);
    case 'leverage':
      return `${row.value}×`;
    case 'seconds':
      return `${row.value} s`;
    case 'count':
      return String(row.value);
  }
}
