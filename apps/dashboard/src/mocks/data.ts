import type {
  PortfolioSnapshot,
  Position,
  Order,
  Strategy,
  RiskState,
  RiskEvaluation,
  ServiceHealth,
  Alert,
  Incident,
  AuditEntry,
  AllocationState,
  ExposureBreakdown,
  PnlAttribution,
  EquityCurvePoint,
  BacktestResult,
} from '../types';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function isoAgo(minutesAgo: number): string {
  return new Date(Date.now() - minutesAgo * 60_000).toISOString();
}

function isoDate(daysAgo: number): string {
  return new Date(Date.now() - daysAgo * 86_400_000).toISOString();
}

// ---------------------------------------------------------------------------
// Portfolio Snapshot
// ---------------------------------------------------------------------------

export const mockPortfolioSnapshot: PortfolioSnapshot = {
  totalEquity: 102_347.82,
  availableBalance: 61_520.14,
  marginUsed: 40_827.68,
  unrealizedPnl: 1_283.46,
  realizedPnlToday: 874.19,
  peakEquity: 104_112.00,
  grossExposure: 78_640.30,
  netExposure: 34_218.55,
  concentrationHhi: 0.28,
  activePositions: 6,
  activeStrategies: 3,
  drawdownFromPeak: 1.69,
};

// ---------------------------------------------------------------------------
// Positions
// ---------------------------------------------------------------------------

export const mockPositions: readonly Position[] = [
  {
    id: 'pos-001',
    environment: 'paper',
    symbol: 'BTCUSDT',
    strategyId: 'example-momentum-v1',
    side: 'long',
    quantity: 0.15,
    avgEntryPrice: 64_820.00,
    currentPrice: 65_142.50,
    unrealizedPnl: 48.38,
    realizedPnl: 0,
    positionType: 'swing',
    openedAt: isoAgo(320),
    updatedAt: isoAgo(2),
  },
  {
    id: 'pos-002',
    environment: 'paper',
    symbol: 'ETHUSDT',
    strategyId: 'example-meanrev-v1',
    side: 'long',
    quantity: 3.2,
    avgEntryPrice: 3_478.40,
    currentPrice: 3_512.80,
    unrealizedPnl: 110.08,
    realizedPnl: 45.60,
    positionType: 'mean_reversion',
    openedAt: isoAgo(185),
    updatedAt: isoAgo(5),
  },
  {
    id: 'pos-003',
    environment: 'paper',
    symbol: 'SOLUSDT',
    strategyId: 'example-breakout-v1',
    side: 'long',
    quantity: 85,
    avgEntryPrice: 148.20,
    currentPrice: 151.65,
    unrealizedPnl: 293.25,
    realizedPnl: 0,
    positionType: 'breakout',
    openedAt: isoAgo(95),
    updatedAt: isoAgo(1),
  },
  {
    id: 'pos-004',
    environment: 'paper',
    symbol: 'BTCUSDT',
    strategyId: 'example-trend-v1',
    side: 'long',
    quantity: 0.22,
    avgEntryPrice: 64_350.00,
    currentPrice: 65_142.50,
    unrealizedPnl: 174.35,
    realizedPnl: 112.80,
    positionType: 'trend',
    openedAt: isoAgo(480),
    updatedAt: isoAgo(3),
  },
  {
    id: 'pos-005',
    environment: 'paper',
    symbol: 'ETHUSDT',
    strategyId: 'example-trend-v1',
    side: 'short',
    quantity: 1.5,
    avgEntryPrice: 3_540.00,
    currentPrice: 3_512.80,
    unrealizedPnl: 40.80,
    realizedPnl: 0,
    positionType: 'trend',
    openedAt: isoAgo(60),
    updatedAt: isoAgo(4),
  },
  {
    id: 'pos-006',
    environment: 'paper',
    symbol: 'SOLUSDT',
    strategyId: 'example-momentum-v1',
    side: 'long',
    quantity: 120,
    avgEntryPrice: 146.80,
    currentPrice: 151.65,
    unrealizedPnl: 582.00,
    realizedPnl: 210.40,
    positionType: 'swing',
    openedAt: isoAgo(720),
    updatedAt: isoAgo(1),
  },
];

// ---------------------------------------------------------------------------
// Orders
// ---------------------------------------------------------------------------

export const mockOrders: readonly Order[] = [
  {
    id: 'ord-001',
    orderId: 'EX-78291',
    traceId: 'tr-a1b2c3',
    environment: 'paper',
    symbol: 'BTCUSDT',
    side: 'buy',
    orderType: 'limit',
    quantity: 0.15,
    price: 64_820.00,
    filledQuantity: 0.15,
    avgFillPrice: 64_818.50,
    fee: 3.24,
    status: 'filled',
    strategyId: 'example-momentum-v1',
    slippageBps: -0.23,
    latencyMs: 42,
    createdAt: isoAgo(320),
  },
  {
    id: 'ord-002',
    orderId: 'EX-78305',
    traceId: 'tr-d4e5f6',
    environment: 'paper',
    symbol: 'ETHUSDT',
    side: 'buy',
    orderType: 'market',
    quantity: 3.2,
    price: null,
    filledQuantity: 3.2,
    avgFillPrice: 3_478.40,
    fee: 5.57,
    status: 'filled',
    strategyId: 'example-meanrev-v1',
    slippageBps: 1.15,
    latencyMs: 28,
    createdAt: isoAgo(185),
  },
  {
    id: 'ord-003',
    orderId: 'EX-78342',
    traceId: 'tr-g7h8i9',
    environment: 'paper',
    symbol: 'SOLUSDT',
    side: 'buy',
    orderType: 'limit',
    quantity: 85,
    price: 148.20,
    filledQuantity: 85,
    avgFillPrice: 148.18,
    fee: 0.63,
    status: 'filled',
    strategyId: 'example-breakout-v1',
    slippageBps: -0.14,
    latencyMs: 35,
    createdAt: isoAgo(95),
  },
  {
    id: 'ord-004',
    orderId: 'EX-78400',
    traceId: 'tr-j1k2l3',
    environment: 'paper',
    symbol: 'BTCUSDT',
    side: 'buy',
    orderType: 'limit',
    quantity: 0.10,
    price: 64_500.00,
    filledQuantity: 0,
    avgFillPrice: null,
    fee: 0,
    status: 'pending',
    strategyId: 'example-momentum-v1',
    slippageBps: null,
    latencyMs: 0,
    createdAt: isoAgo(12),
  },
  {
    id: 'ord-005',
    orderId: 'EX-78410',
    traceId: 'tr-m4n5o6',
    environment: 'paper',
    symbol: 'ETHUSDT',
    side: 'sell',
    orderType: 'limit',
    quantity: 1.0,
    price: 3_580.00,
    filledQuantity: 0,
    avgFillPrice: null,
    fee: 0,
    status: 'pending',
    strategyId: 'example-meanrev-v1',
    slippageBps: null,
    latencyMs: 0,
    createdAt: isoAgo(8),
  },
  {
    id: 'ord-006',
    orderId: 'EX-78250',
    traceId: 'tr-p7q8r9',
    environment: 'paper',
    symbol: 'BTCUSDT',
    side: 'sell',
    orderType: 'market',
    quantity: 0.05,
    price: null,
    filledQuantity: 0.05,
    avgFillPrice: 64_910.00,
    fee: 1.62,
    status: 'filled',
    strategyId: 'example-trend-v1',
    slippageBps: 0.92,
    latencyMs: 19,
    createdAt: isoAgo(400),
  },
  {
    id: 'ord-007',
    orderId: 'EX-78380',
    traceId: 'tr-s1t2u3',
    environment: 'paper',
    symbol: 'SOLUSDT',
    side: 'buy',
    orderType: 'limit',
    quantity: 50,
    price: 145.00,
    filledQuantity: 0,
    avgFillPrice: null,
    fee: 0,
    status: 'cancelled',
    strategyId: 'example-breakout-v1',
    slippageBps: null,
    latencyMs: 0,
    createdAt: isoAgo(150),
  },
  {
    id: 'ord-008',
    orderId: 'EX-78415',
    traceId: 'tr-v4w5x6',
    environment: 'paper',
    symbol: 'ETHUSDT',
    side: 'sell',
    orderType: 'stop',
    quantity: 1.5,
    price: 3_540.00,
    filledQuantity: 1.5,
    avgFillPrice: 3_539.80,
    fee: 2.66,
    status: 'filled',
    strategyId: 'example-trend-v1',
    slippageBps: -0.06,
    latencyMs: 51,
    createdAt: isoAgo(60),
  },
  {
    id: 'ord-009',
    orderId: 'EX-78420',
    traceId: 'tr-y7z8a1',
    environment: 'paper',
    symbol: 'BTCUSDT',
    side: 'buy',
    orderType: 'limit',
    quantity: 0.08,
    price: 63_900.00,
    filledQuantity: 0.04,
    avgFillPrice: 63_898.50,
    fee: 1.28,
    status: 'partial',
    strategyId: 'example-momentum-v1',
    slippageBps: -0.02,
    latencyMs: 33,
    createdAt: isoAgo(25),
  },
  {
    id: 'ord-010',
    orderId: 'EX-78425',
    traceId: 'tr-b2c3d4',
    environment: 'paper',
    symbol: 'SOLUSDT',
    side: 'sell',
    orderType: 'market',
    quantity: 30,
    price: null,
    filledQuantity: 0,
    avgFillPrice: null,
    fee: 0,
    status: 'rejected',
    strategyId: 'example-breakout-v1',
    slippageBps: null,
    latencyMs: 12,
    createdAt: isoAgo(5),
  },
];

// ---------------------------------------------------------------------------
// Strategies
// ---------------------------------------------------------------------------

export const mockStrategies: readonly Strategy[] = [
  {
    id: 'strat-001',
    strategyId: 'example-momentum-v1',
    name: 'BTC Momentum Alpha',
    family: 'momentum',
    versionMajor: 1,
    versionMinor: 3,
    versionPatch: 0,
    description: 'Momentum-based strategy targeting BTC trending periods with adaptive lookback windows.',
    parameters: { lookbackPeriod: 20, momentumThreshold: 0.02, trailingStopPct: 0.015 },
    parameterBounds: { lookbackPeriod: [10, 50], momentumThreshold: [0.005, 0.05] },
    symbols: ['BTCUSDT'],
    intervals: ['15m', '1h', '4h'],
    regimeCompatibility: ['trending', 'volatile'],
    currentStage: 'live',
    maxAllocationPct: 30,
    isActive: true,
    createdAt: isoDate(45),
    updatedAt: isoDate(2),
  },
  {
    id: 'strat-002',
    strategyId: 'example-meanrev-v1',
    name: 'ETH Mean Reversion',
    family: 'mean_reversion',
    versionMajor: 1,
    versionMinor: 1,
    versionPatch: 2,
    description: 'Mean reversion strategy for ETH using Bollinger Band deviation and RSI confirmation.',
    parameters: { bbPeriod: 20, bbStdDev: 2.0, rsiPeriod: 14, rsiOversold: 30, rsiOverbought: 70 },
    parameterBounds: { bbStdDev: [1.5, 3.0], rsiOversold: [20, 40] },
    symbols: ['ETHUSDT'],
    intervals: ['5m', '15m'],
    regimeCompatibility: ['ranging', 'low_volatility'],
    currentStage: 'paper_trial',
    maxAllocationPct: 25,
    isActive: true,
    createdAt: isoDate(30),
    updatedAt: isoDate(1),
  },
  {
    id: 'strat-003',
    strategyId: 'example-breakout-v1',
    name: 'SOL Breakout Hunter',
    family: 'breakout',
    versionMajor: 1,
    versionMinor: 0,
    versionPatch: 4,
    description: 'Identifies and trades SOL breakouts from consolidation zones using volume confirmation.',
    parameters: { consolidationBars: 30, volumeMultiplier: 1.8, breakoutConfirmBars: 3 },
    parameterBounds: { consolidationBars: [15, 60], volumeMultiplier: [1.2, 3.0] },
    symbols: ['SOLUSDT'],
    intervals: ['15m', '1h'],
    regimeCompatibility: ['volatile', 'trending'],
    currentStage: 'approved',
    maxAllocationPct: 20,
    isActive: true,
    createdAt: isoDate(20),
    updatedAt: isoDate(3),
  },
  {
    id: 'strat-004',
    strategyId: 'example-trend-v1',
    name: 'Multi-Asset Trend Follower',
    family: 'trend_following',
    versionMajor: 2,
    versionMinor: 0,
    versionPatch: 1,
    description: 'Cross-asset trend following using EMA crossovers and ADX filtering across BTC, ETH, and SOL.',
    parameters: { emaFast: 12, emaSlow: 26, adxPeriod: 14, adxThreshold: 25 },
    parameterBounds: { emaFast: [5, 20], emaSlow: [20, 50], adxThreshold: [15, 40] },
    symbols: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT'],
    intervals: ['1h', '4h'],
    regimeCompatibility: ['trending'],
    currentStage: 'live',
    maxAllocationPct: 35,
    isActive: true,
    createdAt: isoDate(60),
    updatedAt: isoDate(1),
  },
];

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
// Risk Evaluations
// ---------------------------------------------------------------------------

export const mockRecentRiskEvaluations: readonly RiskEvaluation[] = [
  {
    verdict: 'approved',
    checksPassed: [
      { checkName: 'max_position_size', passed: true, reason: null, currentValue: 0.15, thresholdValue: 0.5 },
      { checkName: 'daily_loss_limit', passed: true, reason: null, currentValue: 874.19, thresholdValue: 5000 },
      { checkName: 'concentration_limit', passed: true, reason: null, currentValue: 0.28, thresholdValue: 0.4 },
    ],
    checksFailed: [],
    utilization: { positionSize: 0.30, dailyLoss: 0.17, concentration: 0.70 },
    evaluatedAt: isoAgo(2),
    traceId: 'tr-a1b2c3',
    symbol: 'BTCUSDT',
    direction: 'long',
  },
  {
    verdict: 'approved',
    checksPassed: [
      { checkName: 'max_position_size', passed: true, reason: null, currentValue: 3.2, thresholdValue: 10.0 },
      { checkName: 'correlation_limit', passed: true, reason: null, currentValue: 0.45, thresholdValue: 0.8 },
    ],
    checksFailed: [],
    utilization: { positionSize: 0.32, correlation: 0.56 },
    evaluatedAt: isoAgo(15),
    traceId: 'tr-d4e5f6',
    symbol: 'ETHUSDT',
    direction: 'long',
  },
  {
    verdict: 'rejected',
    checksPassed: [
      { checkName: 'daily_loss_limit', passed: true, reason: null, currentValue: 874.19, thresholdValue: 5000 },
    ],
    checksFailed: [
      { checkName: 'max_gross_exposure', passed: false, reason: 'Gross exposure would exceed 85% of equity', currentValue: 87_200.00, thresholdValue: 85_000.00 },
    ],
    utilization: { grossExposure: 1.03 },
    evaluatedAt: isoAgo(5),
    traceId: 'tr-b2c3d4',
    symbol: 'SOLUSDT',
    direction: 'long',
  },
  {
    verdict: 'approved',
    checksPassed: [
      { checkName: 'max_position_size', passed: true, reason: null, currentValue: 85, thresholdValue: 200 },
      { checkName: 'daily_loss_limit', passed: true, reason: null, currentValue: 874.19, thresholdValue: 5000 },
    ],
    checksFailed: [],
    utilization: { positionSize: 0.425, dailyLoss: 0.17 },
    evaluatedAt: isoAgo(30),
    traceId: 'tr-g7h8i9',
    symbol: 'SOLUSDT',
    direction: 'long',
  },
  {
    verdict: 'rejected',
    checksPassed: [],
    checksFailed: [
      { checkName: 'kill_switch_check', passed: false, reason: 'Kill switch was temporarily active during maintenance window', currentValue: null, thresholdValue: null },
    ],
    utilization: {},
    evaluatedAt: isoAgo(90),
    traceId: 'tr-x9y0z1',
    symbol: 'BTCUSDT',
    direction: 'short',
  },
];

// ---------------------------------------------------------------------------
// Service Health
// ---------------------------------------------------------------------------

export const mockServiceHealth: readonly ServiceHealth[] = [
  { name: 'api-gateway', status: 'healthy', port: 3000, latencyMs: 12, lastCheckedAt: isoAgo(1), version: '1.4.2', uptime: '14d 6h 23m' },
  { name: 'market-data', status: 'healthy', port: 3001, latencyMs: 8, lastCheckedAt: isoAgo(1), version: '1.2.0', uptime: '14d 6h 23m' },
  { name: 'strategy-engine', status: 'healthy', port: 3002, latencyMs: 15, lastCheckedAt: isoAgo(1), version: '2.1.1', uptime: '7d 2h 10m' },
  { name: 'risk-manager', status: 'healthy', port: 3003, latencyMs: 6, lastCheckedAt: isoAgo(1), version: '1.5.0', uptime: '14d 6h 23m' },
  { name: 'order-executor', status: 'healthy', port: 3004, latencyMs: 22, lastCheckedAt: isoAgo(1), version: '1.3.3', uptime: '14d 6h 23m' },
  { name: 'portfolio-tracker', status: 'healthy', port: 3005, latencyMs: 18, lastCheckedAt: isoAgo(1), version: '1.1.0', uptime: '14d 6h 23m' },
  { name: 'alerting-service', status: 'degraded', port: 3006, latencyMs: 245, lastCheckedAt: isoAgo(1), version: '1.0.4', uptime: '2d 11h 45m' },
  { name: 'audit-logger', status: 'healthy', port: 3007, latencyMs: 10, lastCheckedAt: isoAgo(1), version: '1.2.1', uptime: '14d 6h 23m' },
  { name: 'backtest-runner', status: 'healthy', port: 3008, latencyMs: 35, lastCheckedAt: isoAgo(1), version: '1.4.0', uptime: '14d 6h 23m' },
  { name: 'websocket-hub', status: 'healthy', port: 3009, latencyMs: 4, lastCheckedAt: isoAgo(1), version: '1.1.2', uptime: '14d 6h 23m' },
];

// ---------------------------------------------------------------------------
// Alerts
// ---------------------------------------------------------------------------

export const mockAlerts: readonly Alert[] = [
  {
    id: 'alert-001',
    severity: 'high',
    status: 'active',
    title: 'Alerting service response time elevated',
    message: 'alerting-service p95 latency exceeded 200ms threshold (current: 245ms). Service may have degraded connectivity to notification providers.',
    source: 'monitoring',
    createdAt: isoAgo(35),
    acknowledgedAt: null,
    acknowledgedBy: null,
    resolvedAt: null,
  },
  {
    id: 'alert-002',
    severity: 'medium',
    status: 'acknowledged',
    title: 'BTC funding rate anomaly detected',
    message: 'BTC perpetual funding rate spiked to 0.08% (3-sigma deviation from 30d mean). Consider reducing long exposure.',
    source: 'risk-manager',
    createdAt: isoAgo(120),
    acknowledgedAt: isoAgo(110),
    acknowledgedBy: 'operator-1',
    resolvedAt: null,
  },
  {
    id: 'alert-003',
    severity: 'low',
    status: 'resolved',
    title: 'Backtest queue depth above normal',
    message: 'Backtest runner queue depth reached 12 jobs (threshold: 10). Queue has since cleared.',
    source: 'backtest-runner',
    createdAt: isoAgo(360),
    acknowledgedAt: isoAgo(350),
    acknowledgedBy: 'operator-1',
    resolvedAt: isoAgo(300),
  },
  {
    id: 'alert-004',
    severity: 'critical',
    status: 'resolved',
    title: 'Order executor connection lost to exchange',
    message: 'Lost WebSocket connection to Binance futures API. Reconnection succeeded after 4 retries (total downtime: 18s).',
    source: 'order-executor',
    createdAt: isoAgo(1440),
    acknowledgedAt: isoAgo(1438),
    acknowledgedBy: 'system',
    resolvedAt: isoAgo(1435),
  },
];

// ---------------------------------------------------------------------------
// Incidents
// ---------------------------------------------------------------------------

export const mockIncidents: readonly Incident[] = [
  {
    id: 'inc-001',
    title: 'Alerting service degraded performance',
    status: 'investigating',
    severity: 'high',
    description: 'The alerting service is experiencing elevated response times, impacting notification delivery. Investigating root cause related to upstream notification provider.',
    timeline: [
      { timestamp: isoAgo(35), actor: 'monitoring', action: 'detected', detail: 'P95 latency exceeded 200ms threshold' },
      { timestamp: isoAgo(30), actor: 'operator-1', action: 'acknowledged', detail: 'Investigating alerting-service pod logs' },
      { timestamp: isoAgo(20), actor: 'operator-1', action: 'update', detail: 'Root cause appears to be upstream Slack webhook rate limiting. Evaluating fallback to email delivery.' },
    ],
    createdAt: isoAgo(35),
    resolvedAt: null,
  },
];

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

// ---------------------------------------------------------------------------
// Allocations
// ---------------------------------------------------------------------------

export const mockAllocations: readonly AllocationState[] = [
  {
    strategyId: 'example-momentum-v1',
    allocatedWeight: 0.30,
    currentWeight: 0.28,
    maxWeight: 0.30,
  },
  {
    strategyId: 'example-trend-v1',
    allocatedWeight: 0.35,
    currentWeight: 0.31,
    maxWeight: 0.35,
  },
];

// ---------------------------------------------------------------------------
// Exposure Breakdown
// ---------------------------------------------------------------------------

export const mockExposure: ExposureBreakdown = {
  byAsset: [
    { symbol: 'BTCUSDT', long: 24_048.38, short: 0, net: 24_048.38, pct: 30.58 },
    { symbol: 'ETHUSDT', long: 11_240.96, short: 5_269.20, net: 5_971.76, pct: 20.98 },
    { symbol: 'SOLUSDT', long: 31_087.75, short: 0, net: 31_087.75, pct: 39.53 },
  ],
  byStrategy: [
    { strategyId: 'example-momentum-v1', notional: 27_969.38, pct: 35.56, positionCount: 2 },
    { strategyId: 'example-meanrev-v1', notional: 11_240.96, pct: 14.30, positionCount: 1 },
    { strategyId: 'example-breakout-v1', notional: 12_890.25, pct: 16.39, positionCount: 1 },
    { strategyId: 'example-trend-v1', notional: 19_600.51, pct: 24.92, positionCount: 2 },
  ],
};

// ---------------------------------------------------------------------------
// PnL Attribution
// ---------------------------------------------------------------------------

export const mockPnlAttribution: PnlAttribution = {
  byStrategy: [
    { strategyId: 'example-momentum-v1', realized: 210.40, unrealized: 630.38, total: 840.78 },
    { strategyId: 'example-meanrev-v1', realized: 45.60, unrealized: 110.08, total: 155.68 },
    { strategyId: 'example-breakout-v1', realized: 0, unrealized: 293.25, total: 293.25 },
    { strategyId: 'example-trend-v1', realized: 112.80, unrealized: 215.15, total: 327.95 },
  ],
  byAsset: [
    { symbol: 'BTCUSDT', realized: 112.80, unrealized: 222.73, total: 335.53 },
    { symbol: 'ETHUSDT', realized: 45.60, unrealized: 150.88, total: 196.48 },
    { symbol: 'SOLUSDT', realized: 210.40, unrealized: 875.25, total: 1_085.65 },
  ],
};

// ---------------------------------------------------------------------------
// Equity Curve (24h of 15-min data points = 96 points)
// ---------------------------------------------------------------------------

function generateEquityCurve(): readonly EquityCurvePoint[] {
  const points: EquityCurvePoint[] = [];
  const baseEquity = 100_800;
  const peakEquity = 104_112;
  let equity = baseEquity;

  for (let i = 95; i >= 0; i--) {
    const minutesAgo = i * 15;
    const noise = (Math.sin(i * 0.3) * 400) + (Math.cos(i * 0.17) * 250);
    const trend = ((95 - i) / 95) * 1_547.82;
    equity = baseEquity + trend + noise;
    equity = Math.round(equity * 100) / 100;

    const drawdown = Math.max(0, ((peakEquity - equity) / peakEquity) * 100);

    points.push({
      timestamp: isoAgo(minutesAgo),
      equity,
      drawdown: Math.round(drawdown * 100) / 100,
    });
  }

  return points;
}

export const mockEquityCurve: readonly EquityCurvePoint[] = generateEquityCurve();

// ---------------------------------------------------------------------------
// Backtest Results
// ---------------------------------------------------------------------------

export const mockBacktestResults: readonly BacktestResult[] = [
  {
    id: 'bt-001',
    strategyId: 'example-momentum-v1',
    periodStart: isoDate(90),
    periodEnd: isoDate(1),
    totalTrades: 147,
    winRate: 0.583,
    sharpeRatio: 1.82,
    maxDrawdown: 0.087,
    profitFactor: 1.94,
    totalPnl: 14_230.50,
    evaluatedAt: isoDate(1),
  },
  {
    id: 'bt-002',
    strategyId: 'example-meanrev-v1',
    periodStart: isoDate(60),
    periodEnd: isoDate(1),
    totalTrades: 214,
    winRate: 0.621,
    sharpeRatio: 1.45,
    maxDrawdown: 0.112,
    profitFactor: 1.67,
    totalPnl: 8_715.80,
    evaluatedAt: isoDate(1),
  },
  {
    id: 'bt-003',
    strategyId: 'example-breakout-v1',
    periodStart: isoDate(45),
    periodEnd: isoDate(1),
    totalTrades: 89,
    winRate: 0.494,
    sharpeRatio: 1.28,
    maxDrawdown: 0.145,
    profitFactor: 1.53,
    totalPnl: 5_420.30,
    evaluatedAt: isoDate(1),
  },
];
