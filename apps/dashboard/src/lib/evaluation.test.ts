import { describe, expect, test } from 'vitest';
import { evaluationRows, evaluationStats } from './evaluation';
import type { BacktestRunSummary } from '@/types/ops';

function run(overrides: Partial<BacktestRunSummary>): BacktestRunSummary {
  return {
    job_id: 'job-1',
    strategy_id: 'example-tsmom-v1',
    strategy_family: 'tsmom',
    strategy_version: '1.0.0',
    symbol: 'BTC-USDT',
    interval: '1h',
    start_ts: '2026-01-01T00:00:00+00:00',
    end_ts: '2026-02-01T00:00:00+00:00',
    initial_capital: 100_000,
    is_research_override: false,
    requested_by: 'operator',
    completed_at: '2026-12-07T12:00:00+00:00',
    total_trades: 40,
    net_pnl: 1500,
    return_pct: 1.5,
    sharpe_ratio: 1.2,
    sortino_ratio: 1.6,
    max_drawdown_pct: 4.2,
    win_rate: 0.55,
    profit_factor: 1.4,
    warnings: [],
    ...overrides,
  };
}

describe('evaluationRows', () => {
  test('maps a run, with win rate as a percentage', () => {
    expect(evaluationRows([run({})])[0]).toEqual({
      jobId: 'job-1',
      strategy: 'example-tsmom-v1',
      isResearch: false,
      market: 'BTC-USDT 1h',
      start: '2026-01-01T00:00:00+00:00',
      end: '2026-02-01T00:00:00+00:00',
      trades: 40,
      winRatePct: expect.closeTo(55),
      sharpe: 1.2,
      maxDrawdownPct: 4.2,
      profitFactor: 1.4,
      returnPct: 1.5,
      netPnl: 1500,
      warnings: 0,
      completedAt: '2026-12-07T12:00:00+00:00',
    });
  });

  test('an ad-hoc run without a strategy id is named by its family', () => {
    const [row] = evaluationRows([run({ strategy_id: null, is_research_override: true, win_rate: null })]);
    expect(row.strategy).toBe('tsmom');
    expect(row.isResearch).toBe(true);
    expect(row.winRatePct).toBeNull();
  });
});

describe('evaluationStats', () => {
  test('averages only the metrics a run has and counts profitable runs', () => {
    const rows = evaluationRows([
      run({ job_id: 'a', sharpe_ratio: 1.0, win_rate: 0.5, net_pnl: 100 }),
      run({ job_id: 'b', sharpe_ratio: 2.0, win_rate: 0.6, net_pnl: -50 }),
      run({ job_id: 'c', sharpe_ratio: null, win_rate: null, net_pnl: 0 }),
    ]);

    expect(evaluationStats(rows)).toEqual({ runs: 3, avgSharpe: 1.5, avgWinRatePct: expect.closeTo(55), profitable: 1 });
  });

  test('no runs gives no averages', () => {
    expect(evaluationStats([])).toEqual({ runs: 0, avgSharpe: null, avgWinRatePct: null, profitable: 0 });
  });
});
