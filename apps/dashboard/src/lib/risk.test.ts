import { describe, expect, test } from 'vitest';
import { decisionStats, evaluationRows, limitRows } from './risk';
import type { RiskEvaluationEvent, RiskLimitsDto } from '@/types/risk';
import { RISK_PARAMETERS } from '@/test/riskFixtures';

const limits: RiskLimitsDto = {
  environment: 'paper',
  global_risk_multiplier: 1,
  checks: [
    { check_name: 'max_daily_loss', passed: true, current_value: -3, threshold_value: -5 },
    { check_name: 'max_drawdown', passed: true, current_value: 10, threshold_value: 15 },
    { check_name: 'max_concurrent_positions', passed: false, current_value: 20, threshold_value: 20 },
  ],
  parameters: RISK_PARAMETERS,
};

function event(id: string, verdict: string, failed = 0): RiskEvaluationEvent {
  return {
    event_id: id,
    trace_id: `trace-${id}`,
    created_at: '2026-12-07T12:00:00+00:00',
    payload: {
      symbol: 'BTC-USDT',
      direction: 'long',
      strategy_id: 'sma',
      verdict,
      checks_passed: [{ check_name: 'kill_switch', passed: true }],
      checks_failed: Array.from({ length: failed }, (_, i) => ({ check_name: `c${i}`, passed: false })),
    },
  };
}

describe('limitRows', () => {
  test('utilisation is current over threshold, for losses too', () => {
    const rows = limitRows(limits);
    expect(rows.map((r) => [r.checkName, r.utilizationPct])).toEqual([
      ['max_daily_loss', 60],
      ['max_drawdown', expect.closeTo(66.67, 2)],
      ['max_concurrent_positions', 100],
    ]);
    expect(rows[2]?.passed).toBe(false);
  });

  test('a day in profit uses none of the loss limit', () => {
    const [row] = limitRows({
      ...limits,
      checks: [{ check_name: 'max_daily_loss', passed: true, current_value: 40, threshold_value: -5 }],
    });
    expect(row?.utilizationPct).toBe(0);
  });

  test('a check without numbers has no utilisation', () => {
    const [row] = limitRows({ ...limits, checks: [{ check_name: 'x', passed: true }] });
    expect(row).toMatchObject({ current: null, threshold: null, utilizationPct: null });
  });
});

describe('evaluationRows', () => {
  test('maps audit records to table rows', () => {
    expect(evaluationRows([event('e1', 'rejected', 2)])).toEqual([
      {
        eventId: 'e1',
        evaluatedAt: '2026-12-07T12:00:00+00:00',
        symbol: 'BTC-USDT',
        direction: 'long',
        strategyId: 'sma',
        verdict: 'rejected',
        passedCount: 1,
        failedChecks: ['c0', 'c1'],
        traceId: 'trace-e1',
      },
    ]);
  });

  test('a record missing fields still renders', () => {
    const [row] = evaluationRows([{ event_id: 'e2', trace_id: null, created_at: 'x', payload: {} }]);
    expect(row).toMatchObject({ symbol: '', verdict: 'unknown', passedCount: 0, failedChecks: [], traceId: '' });
  });
});

describe('decisionStats', () => {
  test('approval rate and rejections over the recent decisions', () => {
    const rows = evaluationRows([event('a', 'approved'), event('b', 'rejected', 1), event('c', 'approved'), event('d', 'approved')]);
    expect(decisionStats(rows)).toEqual({ approvalRatePct: 75, rejections: 1 });
  });

  test('no decisions means no approval rate', () => {
    expect(decisionStats([])).toEqual({ approvalRatePct: null, rejections: 0 });
  });
});
