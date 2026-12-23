import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { RiskPage } from './RiskPage';
import type { DashboardRisk, RiskEvaluationEvent } from '@/types/risk';

vi.mock('@/api/client', () => ({
  api: {
    getDashboardRisk: vi.fn(),
  },
}));

import { api } from '@/api/client';
import { RISK_PARAMETERS } from '@/test/riskFixtures';

function evaluation(id: string, verdict: string, failed: string[]): RiskEvaluationEvent {
  return {
    event_id: id,
    trace_id: `trace-${id}`,
    created_at: '2026-12-07T12:00:00+00:00',
    payload: {
      symbol: id === 'e1' ? 'ETH-USDT' : 'SOL-USDT',
      direction: 'long',
      strategy_id: 'sma-cross',
      verdict,
      checks_passed: [{ check_name: 'kill_switch', passed: true }],
      checks_failed: failed.map((name) => ({ check_name: name, passed: false })),
    },
  };
}

const risk: DashboardRisk = {
  timestamp: '2026-12-07T12:00:00+00:00',
  environment: 'paper',
  state: {
    environment: 'paper',
    kill_switch_active: false,
    kill_switch_reason: null,
    maintenance_mode: true,
    global_risk_multiplier: 0.5,
    disabled_symbols: ['DOGE-USDT'],
    updated_at: '2026-12-07T12:00:00+00:00',
    daily_pnl: -3,
    daily_loss_count: 1,
    current_drawdown_pct: 4.25,
    open_position_count: 2,
    gross_exposure: 1000,
    net_exposure: 500,
  },
  limits: {
    environment: 'paper',
    global_risk_multiplier: 0.5,
    checks: [
      { check_name: 'max_daily_loss', passed: true, current_value: -3, threshold_value: -5 },
      { check_name: 'max_drawdown', passed: true, current_value: 4.25, threshold_value: 7.5 },
      { check_name: 'max_concurrent_positions', passed: true, current_value: 2, threshold_value: 20 },
    ],
    parameters: RISK_PARAMETERS,
  },
  evaluations: {
    items: [evaluation('e1', 'rejected', ['max_notional']), evaluation('e2', 'approved', [])],
    total: 2,
  },
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <RiskPage />
    </QueryClientProvider>,
  );
}

describe('RiskPage', () => {
  beforeEach(() => {
    vi.mocked(api.getDashboardRisk).mockReset();
  });

  test('renders the live state, limits and recent decisions', async () => {
    vi.mocked(api.getDashboardRisk).mockResolvedValue(risk);

    renderPage();

    expect(await screen.findByText('0.5x')).toBeInTheDocument();
    expect(screen.getByText('OFF')).toBeInTheDocument();
    expect(screen.getByText('4.25')).toBeInTheDocument(); // drawdown KPI
    expect(screen.getByText('50')).toBeInTheDocument(); // approval rate over 2 decisions
    expect(screen.getByText(/MAINTENANCE MODE/)).toBeInTheDocument();
    expect(screen.getByText('DOGE-USDT')).toBeInTheDocument();
    expect(api.getDashboardRisk).toHaveBeenCalledWith('paper');
  });

  test('each decision shows its day, not only its time', async () => {
    vi.mocked(api.getDashboardRisk).mockResolvedValue(risk);
    renderPage();

    const row = (await screen.findByText('ETH-USDT')).closest('tr') as HTMLElement;
    expect(row.querySelector('td')?.textContent).toMatch(/Dec/);
  });

  test('utilisation rows show what the gate enforces', async () => {
    vi.mocked(api.getDashboardRisk).mockResolvedValue(risk);

    renderPage();

    const row = (await screen.findByText('Daily P&L Loss')).closest('tr');
    const cells = within(row as HTMLElement);
    expect(cells.getByText('-$3.00')).toBeInTheDocument();
    expect(cells.getByText('-$5.00')).toBeInTheDocument();
    expect(cells.getByText('60%')).toBeInTheDocument();
  });

  test('a rejected decision names the checks that failed', async () => {
    vi.mocked(api.getDashboardRisk).mockResolvedValue(risk);

    renderPage();

    const row = (await screen.findByText('ETH-USDT')).closest('tr');
    expect(within(row as HTMLElement).getByText('max_notional')).toBeInTheDocument();
  });

  test('failed parts show a dash or an unavailable table, never mock numbers', async () => {
    vi.mocked(api.getDashboardRisk).mockResolvedValue({
      ...risk,
      state: { error: 'connection refused' },
      limits: { error: 'connection refused' },
    });

    renderPage();

    expect(await screen.findAllByText('—')).not.toHaveLength(0);
    expect(screen.queryByText('0.5x')).not.toBeInTheDocument();
    expect(screen.getByText('Unavailable')).toBeInTheDocument();
    expect(screen.getByText('ETH-USDT')).toBeInTheDocument();
  });

  test('no recorded decisions says so instead of a zero approval rate', async () => {
    vi.mocked(api.getDashboardRisk).mockResolvedValue({ ...risk, evaluations: { items: [], total: 0 } });

    renderPage();

    expect(await screen.findByText('No risk decisions recorded yet')).toBeInTheDocument();
    expect(screen.queryByText('0%')).not.toBeInTheDocument();
  });

  test('a failed request shows the error state', async () => {
    vi.mocked(api.getDashboardRisk).mockRejectedValue(new Error('API error: 502'));

    renderPage();

    expect(await screen.findByRole('alert')).toHaveTextContent('API error: 502');
  });
});
