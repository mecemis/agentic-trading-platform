// Pure mapping from the gateway's risk payload to what the Risk page renders.
import type { RiskEvaluationEvent, RiskLimitsDto } from '@/types/risk';

export interface LimitRow {
  readonly checkName: string;
  readonly current: number | null;
  readonly threshold: number | null;
  /** current / threshold in percent, never below 0; null without numbers. */
  readonly utilizationPct: number | null;
  readonly passed: boolean;
}

function utilisation(current: number | null, threshold: number | null): number | null {
  if (current === null || threshold === null) return null;
  if (threshold === 0) return current === 0 ? 0 : 100;
  // Loss limits are negative on both sides (-3 of -5 = 60 %); a day in
  // profit gives a negative ratio, which uses none of the limit.
  return Math.max(0, (current / threshold) * 100);
}

export function limitRows(limits: RiskLimitsDto): LimitRow[] {
  return limits.checks.map((c) => {
    const current = c.current_value ?? null;
    const threshold = c.threshold_value ?? null;
    return {
      checkName: c.check_name,
      current,
      threshold,
      utilizationPct: utilisation(current, threshold),
      passed: c.passed,
    };
  });
}

export interface EvaluationRow {
  readonly eventId: string;
  readonly evaluatedAt: string;
  readonly symbol: string;
  readonly direction: string;
  readonly strategyId: string;
  readonly verdict: string;
  readonly passedCount: number;
  readonly failedChecks: readonly string[];
  readonly traceId: string;
}

export function evaluationRows(events: readonly RiskEvaluationEvent[]): EvaluationRow[] {
  return events.map((e) => ({
    eventId: e.event_id,
    evaluatedAt: e.created_at,
    symbol: e.payload.symbol ?? '',
    direction: e.payload.direction ?? '',
    strategyId: e.payload.strategy_id ?? '',
    verdict: e.payload.verdict ?? 'unknown',
    passedCount: e.payload.checks_passed?.length ?? 0,
    failedChecks: (e.payload.checks_failed ?? []).map((c) => c.check_name),
    traceId: e.trace_id ?? '',
  }));
}

export interface DecisionStats {
  readonly approvalRatePct: number | null;
  readonly rejections: number;
}

export function decisionStats(rows: readonly EvaluationRow[]): DecisionStats {
  const approved = rows.filter((r) => r.verdict === 'approved').length;
  const rejections = rows.filter((r) => r.verdict === 'rejected').length;
  return {
    approvalRatePct: rows.length > 0 ? (approved / rows.length) * 100 : null,
    rejections,
  };
}
