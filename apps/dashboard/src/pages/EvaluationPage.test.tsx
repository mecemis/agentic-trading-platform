import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { EvaluationPage } from './EvaluationPage';
import type { BacktestRunSummary } from '@/types/ops';

vi.mock('@/api/ops', () => ({
  opsApi: {
    listBacktestResults: vi.fn(),
  },
}));

import { opsApi } from '@/api/ops';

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

const runs = [
  run({}),
  run({ job_id: 'job-2', strategy_id: null, strategy_family: 'breakout', is_research_override: true, net_pnl: -250, sharpe_ratio: 0.4, win_rate: 0.45 }),
];

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <EvaluationPage />
    </QueryClientProvider>,
  );
}

function kpi(label: string): HTMLElement {
  return screen.getByText(label).closest('.metric-card') as HTMLElement;
}

describe('EvaluationPage (completed backtest runs)', () => {
  beforeEach(() => {
    vi.mocked(opsApi.listBacktestResults).mockReset();
  });

  test('lists each run with its metrics', async () => {
    vi.mocked(opsApi.listBacktestResults).mockResolvedValue({ runs });

    renderPage();

    const row = (await screen.findByText('example-tsmom-v1')).closest('tr') as HTMLElement;
    expect(within(row).getByText('BTC-USDT 1h')).toBeInTheDocument();
    expect(within(row).getByText('55.0%')).toBeInTheDocument();
    expect(within(row).getByText('1.20')).toBeInTheDocument();
    expect(within(row).getByText('$1,500.00')).toBeInTheDocument();
    const research = screen.getByText('breakout').closest('tr') as HTMLElement;
    expect(within(research).getByText('research')).toBeInTheDocument();
    expect(within(research).getByText('-$250.00')).toBeInTheDocument();
  });

  test('KPIs average the runs and count the profitable ones', async () => {
    vi.mocked(opsApi.listBacktestResults).mockResolvedValue({ runs });

    renderPage();

    await screen.findByText('example-tsmom-v1');
    expect(within(kpi('Completed Runs')).getByText('2')).toBeInTheDocument();
    expect(within(kpi('Avg Sharpe')).getByText('0.80')).toBeInTheDocument();
    expect(within(kpi('Avg Win Rate')).getByText('50.0')).toBeInTheDocument();
    expect(within(kpi('Profitable Runs')).getByText('1 / 2')).toBeInTheDocument();
  });

  test('no runs points at Backtest Lab', async () => {
    vi.mocked(opsApi.listBacktestResults).mockResolvedValue({ runs: [] });

    renderPage();

    expect(await screen.findByText('No completed backtests yet. Run one in Backtest Lab.')).toBeInTheDocument();
  });

  test('a failed request shows the error and no counts', async () => {
    vi.mocked(opsApi.listBacktestResults).mockRejectedValue(new Error('502 Bad Gateway'));

    renderPage();

    expect(await screen.findByRole('alert')).toHaveTextContent('502 Bad Gateway');
    expect(within(kpi('Completed Runs')).getByText('—')).toBeInTheDocument();
  });
});
