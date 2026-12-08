// Environment
export type TradingEnvironment = 'live' | 'paper' | 'backtest' | 'shadow';

// Position types
export type Side = 'long' | 'short' | 'flat';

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
