// Types for operator Market Data & Backtest Operations (/api/v1/ops/*).

// --- Candle backfill --------------------------------------------------------

export type BackfillStatus =
  | 'queued'
  | 'running'
  | 'paused'
  | 'completed'
  | 'partial'
  | 'failed'
  | 'cancelled';

export type BackfillMode = 'requested_range' | 'missing_only' | 'custom' | 'max_history';

export type MarketType = 'perp' | 'spot';

export interface SymbolValidation {
  readonly symbol: string;
  readonly market_type: string;
  readonly valid: boolean;
  readonly reason: string | null;
  readonly status: string | null;
  readonly onboard_time: string | null;
}

export interface BackfillEstimate {
  readonly binance_calls: number;
  readonly est_seconds: number;
  readonly is_large: boolean;
}

/** Dry-run plan for a backfill request (no DB write). */
export interface CoveragePlan {
  readonly exchange: string;
  readonly symbol: string;
  readonly market_type: string;
  readonly requested_interval: string;
  readonly stored_interval: string;
  readonly note: string | null;
  readonly mode: string;
  readonly start: string;
  readonly end: string;
  readonly expected_candles: number;
  readonly gaps: readonly [string, string][];
  readonly estimate: BackfillEstimate;
  readonly symbol_valid: boolean;
  readonly symbol_reason: string | null;
  readonly onboard_time: string | null;
  readonly cap_violations: readonly string[];
  readonly actionable: boolean;
  /** False while MARKET_DATA_BACKFILL_ENABLED is off; absent from older services. */
  readonly backfill_enabled?: boolean;
  readonly idempotency_key: string;
}

export interface BackfillJob {
  readonly job_id: string;
  readonly status: BackfillStatus;
  readonly exchange: string;
  readonly symbol: string;
  readonly market_type: string;
  readonly requested_interval: string;
  readonly stored_interval: string;
  readonly mode: string;
  readonly requested_start: string;
  readonly requested_end: string;
  readonly progress_pct: number;
  readonly cursor_open_time: string | null;
  readonly expected_candles: number;
  readonly candles_fetched: number;
  readonly candles_inserted: number;
  readonly candles_skipped: number;
  readonly gaps_remaining: readonly unknown[];
  readonly error: string | null;
  readonly requested_by: string;
}

export interface CreateBackfillBody {
  readonly exchange?: string;
  readonly symbol: string;
  readonly interval: string;
  readonly market_type?: MarketType;
  readonly mode: BackfillMode;
  readonly start?: string;
  readonly end?: string;
  readonly confirm?: boolean;
  readonly dry_run?: boolean;
  readonly requested_by?: string;
}

export interface CreateBackfillResult {
  readonly dry_run: boolean;
  readonly created?: boolean;
  readonly plan?: CoveragePlan;
  readonly job?: BackfillJob;
}

// --- Backtest ---------------------------------------------------------------

export type StatusLabel =
  | 'LIVE'
  | 'VALIDATED'
  | 'PAPER'
  | 'SHADOW'
  | 'EXPERIMENTAL'
  | 'RETIRED'
  | 'KILLED'
  | 'PAUSED'
  | string;

export interface CatalogStrategy {
  readonly strategy_id: string;
  readonly name: string | null;
  readonly family: string;
  readonly version: string;
  readonly symbols: readonly string[];
  readonly intervals: readonly string[];
  readonly regime_compatibility: readonly string[];
  readonly parameters: Record<string, unknown>;
  readonly current_stage: string;
  readonly is_active: boolean;
  readonly deactivation_reason: string | null;
  readonly status_label: StatusLabel;
  readonly why: string | null;
  readonly backtestable: boolean;
}

export type BacktestStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';

export interface BacktestJob {
  readonly job_id: string;
  readonly strategy_id: string | null;
  readonly strategy_family: string;
  readonly strategy_version: string | null;
  readonly symbol: string;
  readonly exchange: string;
  readonly market_type: string;
  readonly interval: string;
  readonly start: string;
  readonly end: string;
  readonly config_source: string;
  readonly is_research_override: boolean;
  readonly overrides: Record<string, unknown> | null;
  readonly cost: { readonly slippage_bps: number; readonly fee_rate_bps: number };
  readonly leverage: number;
  readonly initial_capital: number;
  readonly execution_model: string;
  readonly code_git_sha: string | null;
  readonly engine_version: string | null;
  readonly data_policy: string;
  readonly status: BacktestStatus;
  readonly progress_pct: number;
  readonly error: string | null;
  readonly result_id: string | null;
  readonly requested_by: string;
}

export interface BacktestTrade {
  readonly seq: number;
  readonly direction: string;
  readonly entry_at: string;
  readonly entry_price: number;
  readonly exit_at: string | null;
  readonly exit_price: number | null;
  readonly quantity: number;
  readonly pnl: number;
  readonly fee: number;
  readonly slippage_bps: number;
  readonly exit_reason: string | null;
}

export interface BacktestResultData {
  readonly total_trades: number;
  readonly net_pnl: number;
  readonly return_pct: number | null;
  readonly sharpe_ratio: number | null;
  readonly sortino_ratio: number | null;
  readonly max_drawdown_pct: number | null;
  readonly win_rate: number | null;
  readonly profit_factor: number | null;
  readonly avg_trade: number | null;
  readonly fees_paid: number;
  readonly slippage_paid: number;
  readonly long_count: number;
  readonly short_count: number;
  readonly long_pnl: number;
  readonly short_pnl: number;
  readonly final_equity: number;
  readonly equity_curve: readonly [string, number][];
  readonly drawdown_curve: readonly [string, number][];
  readonly per_regime: Record<string, { count: number; pnl: number }> | null;
  readonly warnings: readonly string[];
  readonly trades: readonly BacktestTrade[];
}

export interface BacktestResultResponse {
  readonly job: BacktestJob;
  readonly result: BacktestResultData;
}

export interface CreateBacktestBody {
  readonly strategy_ids: readonly string[];
  readonly symbol: string;
  readonly exchange?: string;
  readonly market_type?: MarketType;
  readonly interval: string;
  readonly start: string;
  readonly end: string;
  readonly config_source?: string;
  readonly overrides?: Record<string, unknown> | null;
  readonly initial_capital?: number;
  readonly slippage_bps?: number;
  readonly fee_rate_bps?: number;
  readonly leverage?: number;
  readonly data_policy?: 'available_only' | 'backfilled_first';
}

export interface CreatedBacktestJob {
  readonly strategy_id: string;
  readonly job_id: string;
  readonly status: BacktestStatus;
  readonly created: boolean;
}

/** backtest-engine GET /ops/backtest/results: one completed run's headline metrics. */
export interface BacktestRunSummary {
  readonly job_id: string;
  readonly strategy_id: string | null;
  readonly strategy_family: string;
  readonly strategy_version: string | null;
  readonly symbol: string;
  readonly interval: string;
  readonly start_ts: string;
  readonly end_ts: string;
  readonly initial_capital: number;
  readonly is_research_override: boolean;
  readonly requested_by: string;
  readonly completed_at: string;
  readonly total_trades: number;
  readonly net_pnl: number;
  /** Percent of initial capital. */
  readonly return_pct: number | null;
  readonly sharpe_ratio: number | null;
  readonly sortino_ratio: number | null;
  /** Percent. */
  readonly max_drawdown_pct: number | null;
  /** Fraction 0..1. */
  readonly win_rate: number | null;
  readonly profit_factor: number | null;
  readonly warnings: readonly string[];
}
