import { describe, expect, test } from 'vitest';
import { auditRows, fmtParameter, riskParameterRows } from './admin';
import type { AuditEventDto } from '@/types/audit';
import { RISK_PARAMETERS } from '@/test/riskFixtures';

function auditEvent(overrides: Partial<AuditEventDto> = {}): AuditEventDto {
  return {
    id: 1,
    event_id: 'e1',
    event_type: 'audit.admin.risk_multiplier_set',
    source: 'api-gateway',
    environment: 'paper',
    trace_id: null,
    actor: 'operator',
    action: 'risk_multiplier_set',
    target: null,
    payload: { multiplier: 0.5 },
    metadata: {},
    created_at: '2026-12-07T18:35:17+00:00',
    ...overrides,
  };
}

describe('auditRows', () => {
  test('maps audit-svc events to table rows', () => {
    const [row] = auditRows([auditEvent({ trace_id: 'tr-1', target: 'BTC-USDT' })]);

    expect(row).toEqual({
      key: 'e1',
      createdAt: '2026-12-07T18:35:17+00:00',
      eventType: 'audit.admin.risk_multiplier_set',
      source: 'api-gateway',
      actor: 'operator',
      action: 'risk_multiplier_set',
      target: 'BTC-USDT',
      environment: 'paper',
      traceId: 'tr-1',
    });
  });

  test('treats an empty target or actor as absent', () => {
    const [row] = auditRows([auditEvent({ target: '', actor: '' })]);

    expect(row.target).toBeNull();
    expect(row.actor).toBeNull();
  });
});

const params = RISK_PARAMETERS;

describe('riskParameterRows', () => {
  test('lists every configured parameter in a fixed order with its unit', () => {
    const rows = riskParameterRows(params);

    expect(rows.map((r) => r.key)).toEqual([
      'max_daily_loss_pct',
      'max_drawdown_pct',
      'max_concurrent_positions',
      'max_position_pct',
      'max_notional',
      'max_gross_exposure_pct',
      'max_net_exposure_pct',
      'max_per_symbol_leverage_default',
      'max_portfolio_aggregate_leverage',
      'stale_data_threshold_s',
    ]);
    expect(rows.find((r) => r.key === 'max_drawdown_pct')).toEqual({
      key: 'max_drawdown_pct',
      value: 15,
      unit: 'pct',
    });
    expect(rows.find((r) => r.key === 'max_notional')?.unit).toBe('usd');
    expect(rows.find((r) => r.key === 'max_concurrent_positions')?.unit).toBe('count');
    expect(rows.find((r) => r.key === 'max_portfolio_aggregate_leverage')?.unit).toBe('leverage');
    expect(rows.find((r) => r.key === 'stale_data_threshold_s')?.unit).toBe('seconds');
  });

  test('gives every percentage limit the pct unit', () => {
    const scaled = riskParameterRows(params)
      .filter((r) => r.unit === 'pct')
      .map((r) => r.key);

    expect(scaled).toEqual([
      'max_daily_loss_pct',
      'max_drawdown_pct',
      'max_position_pct',
      'max_gross_exposure_pct',
      'max_net_exposure_pct',
    ]);
  });
});

describe('fmtParameter', () => {
  test.each([
    [{ key: 'max_drawdown_pct', value: 15, unit: 'pct' }, '15%'],
    [{ key: 'max_notional', value: 50_000, unit: 'usd' }, '$50,000.00'],
    [{ key: 'max_concurrent_positions', value: 20, unit: 'count' }, '20'],
    [{ key: 'max_portfolio_aggregate_leverage', value: 10, unit: 'leverage' }, '10×'],
    [{ key: 'stale_data_threshold_s', value: 60, unit: 'seconds' }, '60 s'],
  ] as const)('formats %o as %s', (row, expected) => {
    expect(fmtParameter(row)).toBe(expected);
  });
});
