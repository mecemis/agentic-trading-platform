// Pure mapping from completed backtest runs to the Evaluation page.
import type { BacktestRunSummary } from '@/types/ops';

export interface EvaluationRow {
  readonly jobId: string;
  readonly strategy: string;
  readonly isResearch: boolean;
  readonly market: string;
  readonly start: string;
  readonly end: string;
  readonly trades: number;
  readonly winRatePct: number | null;
  readonly sharpe: number | null;
  readonly maxDrawdownPct: number | null;
  readonly profitFactor: number | null;
  readonly returnPct: number | null;
  readonly netPnl: number;
  readonly warnings: number;
  readonly completedAt: string;
}

export interface EvaluationStats {
  readonly runs: number;
  readonly avgSharpe: number | null;
  readonly avgWinRatePct: number | null;
  readonly profitable: number;
}

export function evaluationRows(runs: readonly BacktestRunSummary[]): EvaluationRow[] {
  return runs.map((r) => ({
    jobId: r.job_id,
    strategy: r.strategy_id ?? r.strategy_family,
    isResearch: r.is_research_override,
    market: `${r.symbol} ${r.interval}`,
    start: r.start_ts,
    end: r.end_ts,
    trades: r.total_trades,
    winRatePct: r.win_rate === null ? null : r.win_rate * 100,
    sharpe: r.sharpe_ratio,
    maxDrawdownPct: r.max_drawdown_pct,
    profitFactor: r.profit_factor,
    returnPct: r.return_pct,
    netPnl: r.net_pnl,
    warnings: r.warnings.length,
    completedAt: r.completed_at,
  }));
}

function mean(values: readonly (number | null)[]): number | null {
  const known = values.filter((v): v is number => v !== null);
  return known.length === 0 ? null : known.reduce((a, b) => a + b, 0) / known.length;
}

export function evaluationStats(rows: readonly EvaluationRow[]): EvaluationStats {
  return {
    runs: rows.length,
    avgSharpe: mean(rows.map((r) => r.sharpe)),
    avgWinRatePct: mean(rows.map((r) => r.winRatePct)),
    profitable: rows.filter((r) => r.netPnl > 0).length,
  };
}
