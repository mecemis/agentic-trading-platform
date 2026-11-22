// Roles
export type UserRole = 'operator' | 'trader' | 'analyst' | 'admin' | 'viewer';

// Environment
export type TradingEnvironment = 'live' | 'paper' | 'backtest' | 'shadow';

// Strategy types
export type StrategyStage = 'proposed' | 'sandbox' | 'shadow' | 'paper_trial' | 'approved' | 'live' | 'suspended' | 'retired';
export type StrategyFamily = 'momentum' | 'mean_reversion' | 'breakout' | 'trend_following';

// Position/Order types
export type Side = 'long' | 'short' | 'flat';
export type OrderStatus = 'pending' | 'submitted' | 'filled' | 'partial' | 'cancelled' | 'rejected';
export type OrderType = 'market' | 'limit' | 'stop';

// Risk
export type RiskVerdict = 'approved' | 'rejected' | 'modified';
export type ExchangeHealthStatus = 'healthy' | 'degraded' | 'down' | 'unknown';

// Alert/Incident
export type AlertSeverity = 'critical' | 'high' | 'medium' | 'low' | 'info';
export type AlertStatus = 'active' | 'acknowledged' | 'resolved' | 'muted';
export type IncidentStatus = 'open' | 'investigating' | 'mitigating' | 'resolved' | 'postmortem';

// Service health
export type ServiceStatus = 'healthy' | 'degraded' | 'down' | 'unknown';

// Core domain interfaces
export interface Position {
  id: string;
  environment: TradingEnvironment;
  symbol: string;
  strategyId: string;
  side: Side;
  quantity: number;
  avgEntryPrice: number;
  currentPrice: number;
  unrealizedPnl: number;
  realizedPnl: number;
  positionType: string;
  openedAt: string;
  updatedAt: string;
}

export interface Order {
  id: string;
  orderId: string;
  traceId: string;
  environment: TradingEnvironment;
  symbol: string;
  side: string;
  orderType: OrderType;
  quantity: number;
  price: number | null;
  filledQuantity: number;
  avgFillPrice: number | null;
  fee: number;
  status: OrderStatus;
  strategyId: string;
  slippageBps: number | null;
  latencyMs: number;
  createdAt: string;
}

export interface Strategy {
  id: string;
  strategyId: string;
  name: string;
  family: StrategyFamily;
  versionMajor: number;
  versionMinor: number;
  versionPatch: number;
  description: string;
  parameters: Record<string, unknown>;
  parameterBounds: Record<string, unknown>;
  symbols: string[];
  intervals: string[];
  regimeCompatibility: string[];
  currentStage: StrategyStage;
  maxAllocationPct: number;
  isActive: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface PortfolioSnapshot {
  totalEquity: number;
  availableBalance: number;
  marginUsed: number;
  unrealizedPnl: number;
  realizedPnlToday: number;
  peakEquity: number;
  grossExposure: number;
  netExposure: number;
  concentrationHhi: number;
  activePositions: number;
  activeStrategies: number;
  drawdownFromPeak: number;
}

export interface RiskState {
  environment: TradingEnvironment;
  dailyPnl: number;
  dailyLossCount: number;
  peakEquity: number;
  currentDrawdownPct: number;
  openPositionCount: number;
  grossExposure: number;
  netExposure: number;
  killSwitchActive: boolean;
  killSwitchReason: string | null;
  maintenanceMode: boolean;
  globalRiskMultiplier: number;
  disabledSymbols: string[];
}

export interface RiskCheck {
  checkName: string;
  passed: boolean;
  reason: string | null;
  currentValue: number | null;
  thresholdValue: number | null;
}

export interface RiskEvaluation {
  verdict: RiskVerdict;
  checksPassed: RiskCheck[];
  checksFailed: RiskCheck[];
  utilization: Record<string, unknown>;
  evaluatedAt: string;
  traceId: string;
  symbol: string;
  direction: string;
}

export interface ServiceHealth {
  name: string;
  status: ServiceStatus;
  port: number;
  latencyMs: number | null;
  lastCheckedAt: string;
  version: string;
  uptime: string;
}

export interface Alert {
  id: string;
  severity: AlertSeverity;
  status: AlertStatus;
  title: string;
  message: string;
  source: string;
  createdAt: string;
  acknowledgedAt: string | null;
  acknowledgedBy: string | null;
  resolvedAt: string | null;
}

export interface Incident {
  id: string;
  title: string;
  status: IncidentStatus;
  severity: AlertSeverity;
  description: string;
  timeline: IncidentEvent[];
  createdAt: string;
  resolvedAt: string | null;
}

export interface IncidentEvent {
  timestamp: string;
  actor: string;
  action: string;
  detail: string;
}

export interface AuditEntry {
  id: string;
  eventType: string;
  source: string;
  environment: TradingEnvironment;
  traceId: string | null;
  actor: string | null;
  action: string;
  target: string | null;
  payload: Record<string, unknown>;
  createdAt: string;
}

export interface AllocationState {
  strategyId: string;
  allocatedWeight: number;
  currentWeight: number;
  maxWeight: number;
}

export interface ExposureBreakdown {
  byAsset: Array<{ symbol: string; long: number; short: number; net: number; pct: number }>;
  byStrategy: Array<{ strategyId: string; notional: number; pct: number; positionCount: number }>;
}

export interface PnlAttribution {
  byStrategy: Array<{ strategyId: string; realized: number; unrealized: number; total: number }>;
  byAsset: Array<{ symbol: string; realized: number; unrealized: number; total: number }>;
}

export interface BacktestResult {
  id: string;
  strategyId: string;
  periodStart: string;
  periodEnd: string;
  totalTrades: number;
  winRate: number;
  sharpeRatio: number;
  maxDrawdown: number;
  profitFactor: number;
  totalPnl: number;
  evaluatedAt: string;
}

export interface EquityCurvePoint {
  timestamp: string;
  equity: number;
  drawdown: number;
}

// API response wrapper
export interface ApiResponse<T> {
  success: boolean;
  data?: T;
  error?: string;
  meta?: { total: number; page: number; limit: number };
}

// WebSocket message types
export interface WsMessage {
  type: string;
  data: unknown;
  timestamp: string;
}

// User/Auth
export interface User {
  id: string;
  username: string;
  role: UserRole;
  email: string;
}
