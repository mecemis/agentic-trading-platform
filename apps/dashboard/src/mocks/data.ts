import type {
  RiskState,
  AuditEntry,
} from '../types';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function isoAgo(minutesAgo: number): string {
  return new Date(Date.now() - minutesAgo * 60_000).toISOString();
}

// ---------------------------------------------------------------------------
// Risk State
// ---------------------------------------------------------------------------

export const mockRiskState: RiskState = {
  environment: 'paper',
  dailyPnl: 874.19,
  dailyLossCount: 2,
  peakEquity: 104_112.00,
  currentDrawdownPct: 1.69,
  openPositionCount: 6,
  grossExposure: 78_640.30,
  netExposure: 34_218.55,
  killSwitchActive: false,
  killSwitchReason: null,
  maintenanceMode: false,
  globalRiskMultiplier: 1.0,
  disabledSymbols: [],
};

// ---------------------------------------------------------------------------
// Audit Entries
// ---------------------------------------------------------------------------

export const mockAuditEntries: readonly AuditEntry[] = [
  {
    id: 'audit-001',
    eventType: 'order.submitted',
    source: 'order-executor',
    environment: 'paper',
    traceId: 'tr-a1b2c3',
    actor: 'example-momentum-v1',
    action: 'submit_order',
    target: 'BTCUSDT',
    payload: { side: 'buy', quantity: 0.15, price: 64_820 },
    createdAt: isoAgo(320),
  },
  {
    id: 'audit-002',
    eventType: 'order.filled',
    source: 'order-executor',
    environment: 'paper',
    traceId: 'tr-a1b2c3',
    actor: null,
    action: 'order_filled',
    target: 'BTCUSDT',
    payload: { filledQty: 0.15, avgPrice: 64_818.50, fee: 3.24 },
    createdAt: isoAgo(319),
  },
  {
    id: 'audit-003',
    eventType: 'risk.evaluation',
    source: 'risk-manager',
    environment: 'paper',
    traceId: 'tr-b2c3d4',
    actor: 'example-breakout-v1',
    action: 'risk_check',
    target: 'SOLUSDT',
    payload: { verdict: 'rejected', reason: 'Gross exposure would exceed 85% of equity' },
    createdAt: isoAgo(5),
  },
  {
    id: 'audit-004',
    eventType: 'strategy.stage_change',
    source: 'strategy-engine',
    environment: 'paper',
    traceId: null,
    actor: 'operator-1',
    action: 'promote_stage',
    target: 'example-meanrev-v1',
    payload: { from: 'shadow', to: 'paper_trial' },
    createdAt: isoAgo(1500),
  },
  {
    id: 'audit-005',
    eventType: 'system.config_change',
    source: 'risk-manager',
    environment: 'paper',
    traceId: null,
    actor: 'admin-1',
    action: 'update_risk_parameter',
    target: 'global',
    payload: { parameter: 'maxGrossExposurePct', oldValue: 0.80, newValue: 0.85 },
    createdAt: isoAgo(2880),
  },
  {
    id: 'audit-006',
    eventType: 'order.cancelled',
    source: 'order-executor',
    environment: 'paper',
    traceId: 'tr-s1t2u3',
    actor: 'example-breakout-v1',
    action: 'cancel_order',
    target: 'SOLUSDT',
    payload: { reason: 'Signal invalidated - price re-entered consolidation zone' },
    createdAt: isoAgo(150),
  },
  {
    id: 'audit-007',
    eventType: 'incident.created',
    source: 'monitoring',
    environment: 'paper',
    traceId: null,
    actor: 'monitoring',
    action: 'create_incident',
    target: 'alerting-service',
    payload: { severity: 'high', title: 'Alerting service degraded performance' },
    createdAt: isoAgo(35),
  },
  {
    id: 'audit-008',
    eventType: 'auth.login',
    source: 'api-gateway',
    environment: 'paper',
    traceId: null,
    actor: 'operator-1',
    action: 'login',
    target: null,
    payload: { method: 'api_key', ip: '10.0.1.42' },
    createdAt: isoAgo(45),
  },
];

